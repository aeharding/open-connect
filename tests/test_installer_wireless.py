"""Exercise the actual bounded wireless helper with private synthetic files."""

import hashlib
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "cmu/installer"
XML = (
    b"<root>\n<config><name>serial</name><value>example-vehicle</value></config>\r\n"
    b"<config><name>NaviSupported</name><value>FALSE</value></config>\n"
    b"<config><name>NaviCompId</name><value>0x5555</value></config>\n"
    b"<config><name>bWifiSupport</name><value>FALSE</value></config>\n"
    b"<config><name>location</name><value>actual-gps-provider</value></config>\n"
    b"<config><name>bOOBSupport</name><value>FALSE</value></config>\n"
    b"<config><name>NativeNaviSupported</name><value>FALSE</value></config>\n"
    b"<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>\n</root>\n"
)


class InstallerWireless(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        busybox = shutil.which("busybox")
        self.shell = [busybox, "sh"] if busybox else ["/bin/bash"]
        self.feature = self.root / "feature"
        self.tools = self.root / "tools"
        self.feature.mkdir(mode=0o700)
        self.tools.mkdir(mode=0o700)
        if shutil.which("gstat"):
            (self.tools / "stat").symlink_to(shutil.which("gstat"))
        self.target = self.root / "device.xml"
        self.target.write_bytes(XML)
        self.target.chmod(0o640)
        self.boot = self.root / "boot"
        self.boot.symlink_to("00000000-0000-0000-0000-000000000001")
        (self.feature / "boot-id").write_text(self.boot.readlink().as_posix() + "\n")
        (self.feature / "wireless-applied").write_text("0\n")
        (self.feature / "wireless.on").write_text("1\n")
        self.launcher = self.root / "session.py"
        self.launcher.write_text(
            "import os,sys\nfrom pathlib import Path\n"
            "os.setsid()\n"
            f"Path({str(self.root / 'session-pid')!r}).write_text(str(os.getpid()))\n"
            "os.execv(sys.argv[1],sys.argv[1:])\n"
        )
        shutil.copyfile(ASSETS / "wireless-device.awk", self.feature / "wireless-device.awk")
        self.orig_dir = self.root / "open-connect-orig"
        source = (ASSETS / "wireless.sh").read_text()
        source = source.replace("/tmp/open-connect-orig", str(self.orig_dir))
        source = source.replace("/tmp/open-connect/feature", str(self.feature))
        source = source.replace("/tmp/devmgr_config_edit.xml", str(self.target))
        source = source.replace("/tmp/open-connect/boot-id", str(self.boot))
        source = source.replace("/tmp/open-connect", str(self.root))
        source = source.replace('test "$(id -u)" = 0', f'test "$(id -u)" = {os.getuid()}')
        source = source.replace("700:0:0", f"700:{os.getuid()}:{os.getgid()}")
        source = source.replace("$mode:0:0", f"$mode:{os.getuid()}:{os.getgid()}")
        source = source.replace(" = 36:0:0", f" = 36:{os.getuid()}:{os.getgid()}")
        source = source.replace(
            "PATH=/usr/bin:/bin:/usr/sbin:/sbin",
            "PATH=" + shlex.quote(str(self.tools) + os.pathsep + os.environ["PATH"]),
        )
        # Some host BusyBox builds run their applets without searching PATH.
        # Route only the injected commands through explicit private fixtures.
        for name in ("awk", "mv"):
            command = self.tools / name
            command.write_text("#!/bin/sh\nexec " + shlex.quote(shutil.which(name)) + ' "$@"\n')
            command.chmod(0o700)
            source = source.replace(f"\n    {name} ", "\n    " + shlex.quote(str(command)) + " ")
        # macOS has no BusyBox/procfs. Use its real setsid/group/session APIs;
        # Linux CI and the target probe use the unmodified procfs identity read.
        source = source.replace(
            '/bin/sh -c \'exec /bin/busybox setsid /bin/sh "$1" --prepare "$$"\' wireless-worker "$0" &',
            '/bin/sh -c \'exec "$2" "$3" '
            + shlex.join(self.shell)
            + ' "$1" --prepare "$$"\' wireless-worker "$0" '
            + shlex.quote(sys.executable)
            + " "
            + shlex.quote(str(self.launcher))
            + " &",
        )
        if not Path("/proc/self/stat").exists():
            proc = self.root / "process-stat.py"
            proc.write_text(
                "import os,sys,subprocess\n"
                "p=int(sys.argv[1])\n"
                "parent=int(subprocess.check_output(['ps','-p',str(p),'-o','ppid=']))\n"
                "print(f'{p} (worker) S {parent} {os.getpgid(p)} {os.getsid(p)}')\n"
            )
            source = source.replace(
                'read -r process_stat 2>/dev/null < "/proc/$worker/stat"',
                "process_stat=$("
                + shlex.quote(sys.executable)
                + " "
                + shlex.quote(str(proc))
                + ' "$worker" 2>/dev/null)',
            )
            # macOS's old Bash does not time out this RDWR FIFO read. Its host
            # adapter uses select; Linux CI and native probes use BusyBox read.
            timed = self.root / "read-timed.py"
            timed.write_text(
                "import os,select,sys,time\n"
                "fd=int(sys.argv[1]); end=time.monotonic()+int(sys.argv[2]); ppid=os.getppid(); data=b''\n"
                "while time.monotonic()<end:\n"
                " if os.getppid()!=ppid: sys.exit(1)\n"
                " if not select.select([fd],[],[],min(0.1,max(0,end-time.monotonic())))[0]: continue\n"
                " data+=os.read(fd,1)\n"
                " if data.endswith(b'\\n'): print(data.decode().rstrip('\\n')); sys.exit(0)\n"
                "sys.exit(1)\n"
            )
            command = shlex.join([sys.executable, str(timed)])
            source = source.replace(
                "IFS= read -r -t 12 permission <&4", f"permission=$({command} 4 12)"
            ).replace("IFS= read -r -t 1 acknowledged <&3", f"acknowledged=$({command} 3 1)")
        self.version_ini = self.root / "version.ini"
        self.version_ini.write_text(
            'JCI_SW_VER="MAZ_CMU-150_74.00.324"\nJCI_SW_VER_PATCH="A"\nJCI_SW_FLAVOR="cmu150_NA"\n'
        )
        source = source.replace("/jci/version.ini", str(self.version_ini))
        self.originals = []
        for name, path, digest in (
            (
                "master",
                "/etc/devmgr_config_master.xml",
                "9f1811e2d9a905ba9060a9c20b8d91c18aaa5c079512e3261b51cf0114fc857b",
            ),
            (
                "eem",
                "/jci/vbs/modules/libjcimod_eem.so",
                "0160354861d0dddf09f05dc69df95f14be074de706a4d7656166666d587439d9",
            ),
            (
                "manager",
                "/jci/devicemanager/libdevicemanager.so",
                "88d6291d74fe993536ec724064b8ccfbc133b2341282b93cfc7fb2927fbbc563",
            ),
        ):
            fixture = self.root / name
            fixture.write_text("synthetic original " + name + "\n")
            self.originals.append((fixture, fixture.read_bytes()))
            source = source.replace(path, str(fixture)).replace(
                digest, hashlib.sha256(fixture.read_bytes()).hexdigest()
            )
        self.tcp_ll = self.root / "tcp_low_latency"
        self.tcp_rm = self.root / "tcp_rmem"
        self.tcp_wm = self.root / "tcp_wmem"
        self.tcp_ssai = self.root / "tcp_slow_start_after_idle"
        self.tcp_tdup = self.root / "tcp_thin_dupack"
        self.tcp_tlin = self.root / "tcp_thin_linear_timeouts"
        self.tcp_nms = self.root / "tcp_no_metrics_save"
        self.irq55_dir = self.root / "irq55"
        self.irq55_dir.mkdir(mode=0o700)
        self.irq55_mmc0 = self.irq55_dir / "mmc0"
        self.irq55_mmc0.mkdir(mode=0o700)
        self.irq55_aff = self.irq55_dir / "smp_affinity"
        self.irq55_aff.write_text("1\n")
        self.irq38_dir = self.root / "irq38"
        self.irq38_dir.mkdir(mode=0o700)
        self.irq38_ipu = self.irq38_dir / "imx-ipuv3"
        self.irq38_ipu.mkdir(mode=0o700)
        self.irq38_aff = self.irq38_dir / "smp_affinity"
        self.irq38_aff.write_text("1\n")
        self.irq44_dir = self.root / "irq44"
        self.irq44_dir.mkdir(mode=0o700)
        self.irq44_vpu = self.irq44_dir / "VPU_CODEC_IRQ"
        self.irq44_vpu.mkdir(mode=0o700)
        self.irq44_aff = self.irq44_dir / "smp_affinity"
        self.irq44_aff.write_text("1\n")
        self.tcp_sysctls = (
            self.tcp_ll,
            self.tcp_rm,
            self.tcp_wm,
            self.tcp_ssai,
            self.tcp_tdup,
            self.tcp_tlin,
            self.tcp_nms,
        )
        self.ap_path = self.root / "ap_profiles.xml"
        self.sw_path = self.root / "start_wifi.sh"
        self.wf_path = self.root / "wl128x-fw-4-sr.bin"
        self.bds_path = self.root / "BdsConfiguration.xml"
        self.fw_path = self.root / "jci-fw.sh"
        self.mount_log = self.root / "mounts.log"
        self.mount_stub = self.tools / "mount"
        self.mount_stub.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$*" >> {shlex.quote(str(self.mount_log))}\n'
        )
        self.mount_stub.chmod(0o700)
        source = source.replace("/proc/sys/net/ipv4/tcp_low_latency", str(self.tcp_ll))
        source = source.replace("/proc/sys/net/ipv4/tcp_rmem", str(self.tcp_rm))
        source = source.replace("/proc/sys/net/ipv4/tcp_wmem", str(self.tcp_wm))
        source = source.replace("/proc/sys/net/ipv4/tcp_slow_start_after_idle", str(self.tcp_ssai))
        source = source.replace("/proc/sys/net/ipv4/tcp_thin_dupack", str(self.tcp_tdup))
        source = source.replace("/proc/sys/net/ipv4/tcp_thin_linear_timeouts", str(self.tcp_tlin))
        source = source.replace("/proc/sys/net/ipv4/tcp_no_metrics_save", str(self.tcp_nms))
        source = source.replace("/proc/irq/55/mmc0", str(self.irq55_mmc0))
        source = source.replace("/proc/irq/55/smp_affinity", str(self.irq55_aff))
        source = source.replace("/proc/irq/38/imx-ipuv3", str(self.irq38_ipu))
        source = source.replace("/proc/irq/38/smp_affinity", str(self.irq38_aff))
        source = source.replace("/proc/irq/44/VPU_CODEC_IRQ", str(self.irq44_vpu))
        source = source.replace("/proc/irq/44/smp_affinity", str(self.irq44_aff))
        source = source.replace("/jci/nms/ap_profiles.xml", str(self.ap_path))
        source = source.replace("/jci/scripts/start_wifi.sh", str(self.sw_path))
        self.composed_root = self.root / "data_persist/open-connect/composed"
        self.composed_root.mkdir(parents=True, mode=0o700)
        source = source.replace(
            "/tmp/mnt/data_persist/open-connect/composed/", str(self.composed_root) + "/"
        )
        source = source.replace(
            "/lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin", str(self.wf_path)
        )
        source = source.replace("/jci/bds/BdsConfiguration.xml", str(self.bds_path))
        source = source.replace("/jci/scripts/jci-fw.sh", str(self.fw_path))
        source = source.replace("/bin/busybox mount ", shlex.quote(str(self.mount_stub)) + " ")
        self.umount_log = self.root / "umounts.log"
        self.umount_stub = self.tools / "umount"
        self.umount_stub.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$*" >> {shlex.quote(str(self.umount_log))}\n'
        )
        self.umount_stub.chmod(0o700)
        source = source.replace("/bin/busybox umount ", shlex.quote(str(self.umount_stub)) + " ")
        self.script = self.root / "wireless.sh"
        self.script.write_text(source)

    def run_helper(self):
        return subprocess.run([*self.shell, self.script], capture_output=True, text=True, timeout=5)

    def assert_released(self, applied):
        self.assertTrue((self.feature / "wireless-ready").is_file())
        self.assertEqual((self.feature / "wireless-applied").read_text(), f"{applied}\n")

    def test_invalid_or_unreadable_boot_identity_refuses_before_preparation(self):
        original = self.script.read_text()
        valid = self.boot.readlink().as_posix()
        for identity in ("-" * 36, "f" * 36, valid[:-1] + "g"):
            with self.subTest(identity=identity):
                self.boot.unlink()
                self.boot.symlink_to(identity)
                (self.feature / "boot-id").write_text(identity + "\n")
                result = self.run_helper()
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / "session-pid").exists())
                self.assertFalse((self.feature / "wireless-ready").exists())
                self.assertEqual(self.target.read_bytes(), XML)
        self.boot.unlink()
        self.boot.symlink_to(valid)
        (self.feature / "boot-id").write_text(valid + "\n")
        for command in ("cat", "readlink"):
            for output in (valid, ""):
                with self.subTest(command=command, output=output):
                    injected = (
                        f'{command}() {{ printf "%s\\n" {shlex.quote(output)}; return 1; }}\n'
                    )
                    self.script.write_text(
                        original.replace("live_boot=", injected + "live_boot=", 1)
                    )
                    result = self.run_helper()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse((self.root / "session-pid").exists())
                    self.assertFalse((self.feature / "wireless-ready").exists())
                    self.assertEqual(self.target.read_bytes(), XML)

    def test_changes_only_claimed_flags_and_preserves_metadata_and_physical_inputs(self):
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        expected = XML
        for name in (b"bWifiSupport", b"bOOBSupport"):
            old = b"<name>" + name + b"</name><value>FALSE</value>"
            expected = expected.replace(old, old.replace(b"FALSE", b"TRUE"))
        expected = expected.replace(
            b"<name>uiIAPRestartChargingThreshold</name><value>90</value>",
            b"<name>uiIAPRestartChargingThreshold</name><value>101</value>",
        )
        self.assertEqual(self.target.read_bytes(), expected)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.target.stat().st_uid, os.getuid())
        self.assertEqual(self.target.stat().st_gid, os.getgid())
        self.assertEqual((self.feature / "wireless-original.xml").read_bytes(), XML)
        for path, content in self.originals:
            self.assertEqual(path.read_bytes(), content)
        self.assert_released(1)

    def test_malformed_flags_leave_original_and_release_device_manager(self):
        invalid = XML.replace(b"bOOBSupport", b"unknownCapability")
        self.target.write_bytes(invalid)
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), invalid)
        self.assert_released(0)

    def test_duplicate_flag_is_not_partially_published(self):
        duplicate = XML + b"<config><name>bWifiSupport</name><value>FALSE</value></config>\n"
        self.target.write_bytes(duplicate)
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), duplicate)
        self.assert_released(0)

    def test_changed_physical_input_is_not_bypassed_by_conditional_errexit(self):
        path = self.originals[0][0]
        path.write_text("later foreign change\n")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), XML)
        self.assertEqual(path.read_text(), "later foreign change\n")
        self.assert_released(0)

    def test_differently_formatted_duplicate_flag_is_not_ignored(self):
        duplicate = XML + b"<config> <name>bWifiSupport</name><value>FALSE</value></config>\n"
        self.target.write_bytes(duplicate)
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), duplicate)
        self.assert_released(0)

    def test_foreign_stage_is_preserved(self):
        stage = self.feature / "wireless-new.xml"
        stage.write_text("another provider\n")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stage.read_text(), "another provider\n")
        self.assertEqual(self.target.read_bytes(), XML)
        self.assert_released(0)

    def test_symlink_input_is_preserved(self):
        actual = self.root / "elsewhere.xml"
        self.target.rename(actual)
        self.target.symlink_to(actual)
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.target.is_symlink())
        self.assertEqual(actual.read_bytes(), XML)
        self.assert_released(0)

    def test_prepare_rejects_wrong_arg_count_under_set_e(self):
        for idx, extra_args in enumerate((["--prepare"], ["--prepare", "1", "2"])):
            with self.subTest(args=extra_args):
                ack = self.root / f"prepare-ack-{idx}"
                go = self.root / f"prepare-go-{idx}"
                go.write_text("go\n")
                cmd = (
                    shlex.join([*self.shell, str(self.script), *extra_args])
                    + f" 3>{shlex.quote(str(ack))} 4<{shlex.quote(str(go))}"
                )
                result = subprocess.run(
                    [*self.shell, "-c", cmd],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr, "")
                self.assertEqual(ack.read_text(), "")
                self.assertEqual(self.target.read_bytes(), XML)

    def test_truncated_process_stat_does_not_bypass_set_e(self):
        lines = self.script.read_text().splitlines(keepends=True)
        matches = [
            i
            for i, line in enumerate(lines)
            if line.startswith(("read -r process_stat", "process_stat=$("))
        ]
        self.assertEqual(len(matches), 1)
        lines[matches[0]] = 'process_stat="$worker (worker) S $$"\n'
        self.script.write_text("".join(lines))
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), XML)
        self.assert_released(0)

    def test_forged_or_missing_worker_ack_fails_closed(self):
        saved_script = self.script.read_text()
        try:
            for label, patch in (
                (
                    "forged_ack",
                    lambda s: s.replace("printf '%s\\n' \"$$\" >&3", "printf '999999\\n' >&3", 1),
                ),
                (
                    "missing_ack",
                    lambda s: s.replace("printf '%s\\n' \"$$\" >&3", ":", 1).replace(
                        'while test "$a" -lt 10;', 'while test "$a" -lt 1;', 1
                    ),
                ),
            ):
                with self.subTest(case=label):
                    self._reset_wireless_run()
                    (self.feature / "wireless.on").write_text("1\n")
                    patched = patch(saved_script)
                    self.assertNotEqual(patched, saved_script)
                    self.script.write_text(patched)
                    result = self.run_helper()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(self.target.read_bytes(), XML)
                    self.assert_released(0)
                    st = self.read_devmgr_status()
                    self.assertEqual(st["status"], "fail_open")
                    self.assertEqual(st["reason"], "setup_error")
                    self.assertEqual(st["wireless"], "1")
                    self.assertEqual(st["applied"], "0")
                    self.assertEqual(st["step"], "worker_ack")
                    self.assertEqual(st["devmgr"], "skipped")
                    self.assertEqual(st["aa_prep"], "0")
                    self.assertEqual(st["tune"], "0")
        finally:
            self.script.write_text(saved_script)

    def replace_awk(self, after):
        script = self.tools / "awk"
        script.write_text(
            "#!/bin/sh\n" + shlex.quote(shutil.which("awk")) + ' "$@" || exit\n' + after
        )
        script.chmod(0o700)

    def test_concurrent_generation_is_not_overwritten(self):
        self.replace_awk("printf 'foreign generation\\n' > " + shlex.quote(str(self.target)) + "\n")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_text(), "foreign generation\n")
        self.assert_released(0)

    def test_same_bytes_on_replacement_inode_are_not_adopted(self):
        target = shlex.quote(str(self.target))
        self.replace_awk(f"cp {target} {target}.next && mv {target}.next {target}\n")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), XML)
        self.assert_released(0)

    def test_wrong_boot_refuses_without_signaling_readiness(self):
        self.boot.unlink()
        self.boot.symlink_to("00000000-0000-0000-0000-000000000002")
        result = self.run_helper()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.feature / "wireless-ready").exists())
        self.assertEqual(self.target.read_bytes(), XML)

    def test_missing_or_malformed_boot_marker_refuses_before_preparation(self):
        for value in (None, "invalid", "00000000-0000-0000-0000-000000000001\n"):
            with self.subTest(value=value):
                self.boot.unlink(missing_ok=True)
                if value is not None:
                    self.boot.symlink_to(value)
                result = self.run_helper()
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertFalse((self.feature / "wireless-ready").exists())
                self.assertEqual(self.target.read_bytes(), XML)

    def test_feature_boot_marker_requires_exact_regular_uuid_line(self):
        marker = self.feature / "boot-id"
        valid = self.boot.readlink().as_posix()
        for content in (valid + "\n\n", valid, valid + "\r\n", valid + "\nextra\n"):
            with self.subTest(content=content):
                marker.write_text(content)
                result = self.run_helper()
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertEqual(marker.read_bytes(), content.encode())
                self.assertFalse((self.root / "session-pid").exists())
                self.assertFalse((self.feature / "wireless-ready").exists())
                self.assertEqual(self.target.read_bytes(), XML)
        marker.unlink()
        target = self.root / "foreign-boot-id"
        target.write_text(valid + "\n")
        marker.symlink_to(target)
        result = self.run_helper()
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertTrue(marker.is_symlink())
        self.assertFalse((self.root / "session-pid").exists())
        self.assertEqual(self.target.read_bytes(), XML)
        marker.unlink()
        marker.mkdir()
        result = self.run_helper()
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertTrue(marker.is_dir())
        self.assertFalse((self.root / "session-pid").exists())
        self.assertEqual(self.target.read_bytes(), XML)

    def interrupt_at(self, marker, expected):
        process = subprocess.Popen(
            [*self.shell, self.script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 3
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(marker.exists())
            started = time.monotonic()
            # Match BusyBox timeout: TERM only the supervisor's positive PID.
            os.kill(process.pid, signal.SIGTERM)
            out, error = process.communicate(timeout=3)
            self.assertEqual(process.returncode, 0, (out, error))
            self.assertLess(time.monotonic() - started, 3)
            self.assert_released(expected)
            content = self.target.read_bytes()
            time.sleep(0.2)
            self.assertEqual(self.target.read_bytes(), content)
            return content
        finally:
            # Match the live session leader's identity before cleaning a failed
            # host probe; never signal a remembered or unrelated process group.
            pid_file = self.root / "session-pid"
            if pid_file.exists():
                child = int(pid_file.read_text())
                live = subprocess.run(
                    ["ps", "-p", str(child), "-o", "command="],
                    capture_output=True,
                    text=True,
                )
                if str(self.root) in live.stdout and os.getpgid(child) == child:
                    os.killpg(child, signal.SIGKILL)
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            process.communicate(timeout=3)

    def test_positive_pid_termination_releases_original_initialization(self):
        marker = self.root / "waiting"
        self.replace_awk("touch " + shlex.quote(str(marker)) + "\nsleep 10\n")
        self.assertEqual(self.interrupt_at(marker, 0), XML)
        st = self.read_devmgr_status()
        self.assertEqual(st["status"], "fail_open")
        self.assertEqual(st["reason"], "interrupted")
        self.assertEqual(st["applied"], "0")
        self.assertEqual(st["step"], "worker_run")
        self.assertEqual(st["devmgr"], "incomplete")

    def pause_launcher(self, after_session):
        marker = self.root / "launcher-waiting"
        source = self.launcher.read_text()
        pause = f"Path({str(marker)!r}).touch()\n__import__('time').sleep(10)\n"
        location = "os.setsid()\n"
        source = source.replace(location, location + pause if after_session else pause + location)
        self.launcher.write_text(source)
        return marker

    def test_positive_pid_termination_before_session_does_not_authorize_preparation(self):
        self.assertEqual(self.interrupt_at(self.pause_launcher(False), 0), XML)
        st = self.read_devmgr_status()
        self.assertEqual(st["status"], "fail_open")
        self.assertEqual(st["reason"], "interrupted")
        self.assertEqual(st["applied"], "0")
        self.assertEqual(st["step"], "worker_ack")
        self.assertEqual(st["devmgr"], "skipped")

    def test_positive_pid_termination_after_session_before_ack_does_not_authorize_preparation(self):
        self.assertEqual(self.interrupt_at(self.pause_launcher(True), 0), XML)
        st = self.read_devmgr_status()
        self.assertEqual(st["status"], "fail_open")
        self.assertEqual(st["reason"], "interrupted")
        self.assertEqual(st["applied"], "0")
        self.assertEqual(st["step"], "worker_ack")
        self.assertEqual(st["devmgr"], "skipped")

    def test_positive_pid_termination_before_xml_rename_cannot_publish_later(self):
        marker = self.root / "before-rename"
        wrapper = self.tools / "mv"
        wrapper.write_text(
            '#!/bin/sh\nif test "$2" = ' + shlex.quote(str(self.target)) + "; then\n"
            "touch "
            + shlex.quote(str(marker))
            + "\nsleep 10\nfi\nexec "
            + shlex.quote(shutil.which("mv"))
            + ' "$@"\n'
        )
        wrapper.chmod(0o700)
        self.assertEqual(self.interrupt_at(marker, 0), XML)
        st = self.read_devmgr_status()
        self.assertEqual(st["status"], "fail_open")
        self.assertEqual(st["reason"], "interrupted")
        self.assertEqual(st["applied"], "0")
        self.assertEqual(st["step"], "worker_run")
        self.assertEqual(st["devmgr"], "incomplete")

    def test_positive_pid_termination_after_xml_rename_reports_applied_policy(self):
        marker = self.root / "after-rename"
        wrapper = self.tools / "mv"
        wrapper.write_text(
            "#!/bin/sh\n" + shlex.quote(shutil.which("mv")) + ' "$@" || exit\n'
            'if test "$2" = ' + shlex.quote(str(self.target)) + "; then\n"
            "touch " + shlex.quote(str(marker)) + "\nsleep 10\nfi\n"
        )
        wrapper.chmod(0o700)
        content = self.interrupt_at(marker, 1)
        self.assertEqual(
            content,
            XML.replace(
                b"<name>bWifiSupport</name><value>FALSE</value>",
                b"<name>bWifiSupport</name><value>TRUE</value>",
            )
            .replace(
                b"<name>bOOBSupport</name><value>FALSE</value>",
                b"<name>bOOBSupport</name><value>TRUE</value>",
            )
            .replace(
                b"<name>uiIAPRestartChargingThreshold</name><value>90</value>",
                b"<name>uiIAPRestartChargingThreshold</name><value>101</value>",
            ),
        )
        st = self.read_devmgr_status()
        self.assertEqual(st["status"], "degraded")
        self.assertEqual(st["reason"], "interrupted_after_apply")
        self.assertEqual(st["applied"], "1")
        self.assertEqual(st["step"], "worker_run")
        self.assertEqual(st["devmgr"], "incomplete")

    def test_early_failure_before_worker_launch_releases_device_manager_without_unbound_var(self):
        # Pre-existing wireless-ack triggers EXIT trap before background worker launches ($! unset).
        (self.feature / "wireless-ack").write_text("stale\n")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assert_released(0)
        self.assertEqual(self.target.read_bytes(), XML)

    def test_wireless_latency_tuning_applies_only_on_exact_stock_hashes(self):
        pkg_id = "b" * 64
        pkg_dir = self.composed_root / pkg_id
        pkg_dir.mkdir(mode=0o700)
        comp_ap = pkg_dir / "ap_profiles.xml"
        comp_sw = pkg_dir / "start_wifi.sh"
        comp_ap.write_text("<AP_PROFILES/>\n")
        comp_ap.chmod(0o600)
        comp_sw.write_text("#!/bin/sh\ntouch /var/run/start_wifi_ready\n")
        comp_sw.chmod(0o700)
        self.ap_path.write_text("<AP_PROFILES>stock</AP_PROFILES>\n")
        self.sw_path.write_text("#!/bin/sh\n# stock\n")

        staged_ap = self.feature / "ap_profiles.xml"
        staged_sw = self.feature / "start_wifi.sh"
        orig_ap = self.orig_dir / "ap_profiles.xml"
        orig_sw = self.orig_dir / "start_wifi.sh"

        def reset_run(link=True):
            self.target.write_bytes(XML)
            for name in (
                "wireless-ready",
                "wireless-original.xml",
                "wireless-ack",
                "wireless-go",
                "ap_profiles.xml",
                "start_wifi.sh",
            ):
                p = self.feature / name
                if p.exists() or p.is_symlink():
                    p.unlink()
            if self.orig_dir.is_symlink():
                self.orig_dir.unlink()
            elif self.orig_dir.exists():
                shutil.rmtree(self.orig_dir)
            for p in (self.mount_log, self.umount_log, *self.tcp_sysctls):
                p.unlink(missing_ok=True)
            self.irq55_aff.write_text("1\n")
            self.irq38_aff.write_text("1\n")
            self.irq44_aff.write_text("1\n")
            if link:
                staged_ap.symlink_to(comp_ap)
                staged_sw.symlink_to(comp_sw)

        reset_run()
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assert_released(1)
        self.assertEqual(self.tcp_ll.read_text(), "1\n")
        self.assertEqual(self.tcp_rm.read_text(), "4096 262144 1048576\n")
        self.assertEqual(self.tcp_wm.read_text(), "4096 65536 770048\n")
        self.assertEqual(self.tcp_ssai.read_text(), "0\n")
        self.assertEqual(self.tcp_tdup.read_text(), "1\n")
        self.assertEqual(self.tcp_tlin.read_text(), "1\n")
        self.assertEqual(self.tcp_nms.read_text(), "1\n")
        self.assertEqual(self.irq55_aff.read_text(), "2\n")
        self.assertEqual(self.irq38_aff.read_text(), "2\n")
        self.assertEqual(self.irq44_aff.read_text(), "2\n")
        self.assertTrue(staged_ap.is_symlink())
        self.assertTrue(staged_sw.is_symlink())
        self.assertTrue(orig_ap.is_file() and orig_ap.stat().st_size == 0)
        self.assertTrue(orig_sw.is_file() and orig_sw.stat().st_size == 0)
        mounts = self.mount_log.read_text().splitlines()
        self.assertIn(f"-n -o bind {self.ap_path} {orig_ap}", mounts)
        self.assertIn(f"-n -o bind {comp_ap} {self.ap_path}", mounts)
        self.assertIn(f"-n -o bind {self.sw_path} {orig_sw}", mounts)
        self.assertIn(f"-n -o bind {comp_sw} {self.sw_path}", mounts)

        # Wrong modes (0644 instead of 0600/0700) fail closed and skip bind-mounts.
        reset_run()
        comp_ap.chmod(0o644)
        comp_sw.chmod(0o600)
        r_mode = self.run_helper()
        self.assertEqual(r_mode.returncode, 0, r_mode.stderr)
        self.assert_released(1)
        self.assertFalse(self.mount_log.exists())
        comp_ap.chmod(0o600)
        comp_sw.chmod(0o700)

        # Symlink targets are refused.
        reset_run()
        real_ap = self.root / "real_ap.xml"
        real_sw = self.root / "real_sw.sh"
        real_ap.write_text("<AP_PROFILES/>\n")
        real_sw.write_text("#!/bin/sh\n")
        self.ap_path.unlink()
        self.sw_path.unlink()
        self.ap_path.symlink_to(real_ap)
        self.sw_path.symlink_to(real_sw)
        r_sym = self.run_helper()
        self.assertEqual(r_sym.returncode, 0, r_sym.stderr)
        self.assert_released(1)
        self.assertFalse(self.mount_log.exists())

        # Regular (non-symlink) staged targets are preserved untouched and skipped.
        reset_run(link=False)
        self.ap_path.unlink()
        self.sw_path.unlink()
        self.ap_path.write_text("<AP_PROFILES>stock</AP_PROFILES>\n")
        self.sw_path.write_text("#!/bin/sh\n# stock\n")
        staged_ap.write_text("foreign-ap\n")
        staged_sw.write_text("foreign-sw\n")
        r_exist = self.run_helper()
        self.assertEqual(r_exist.returncode, 0, r_exist.stderr)
        self.assert_released(1)
        self.assertEqual(staged_ap.read_text(), "foreign-ap\n")
        self.assertEqual(staged_sw.read_text(), "foreign-sw\n")
        self.assertFalse(self.mount_log.exists())

        # Failed mount rolls back orig aliases cleanly while still releasing wireless-ready=1.
        reset_run()
        self.mount_stub.write_text("#!/bin/sh\nexit 1\n")
        self.mount_stub.chmod(0o700)
        r_mntfail = self.run_helper()
        self.assertEqual(r_mntfail.returncode, 0, r_mntfail.stderr)
        self.assert_released(1)
        self.assertFalse(orig_ap.exists())
        self.assertFalse(orig_sw.exists())

        # prepare() failure before mv skips tune_wireless() entirely (including TCP sysctls).
        reset_run()
        self.mount_stub.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$*" >> {shlex.quote(str(self.mount_log))}\n'
        )
        self.mount_stub.chmod(0o700)
        self.target.write_bytes(XML.replace(b"bOOBSupport", b"unknownCapability"))
        r_prefail = self.run_helper()
        self.assertEqual(r_prefail.returncode, 0, r_prefail.stderr)
        self.assert_released(0)
        for p in self.tcp_sysctls:
            self.assertFalse(p.exists())
        self.assertEqual(self.irq55_aff.read_text(), "1\n")
        self.assertEqual(self.irq38_aff.read_text(), "1\n")
        self.assertEqual(self.irq44_aff.read_text(), "1\n")
        self.assertFalse(self.mount_log.exists())

    def test_prepare_aa_wireless_independent_and_coexisting_modes(self):
        pkg_id = "c" * 64
        pkg_dir = self.composed_root / pkg_id
        pkg_dir.mkdir(mode=0o700)
        comp_bds = pkg_dir / "BdsConfiguration.xml"
        comp_fw = pkg_dir / "jci-fw.sh"
        comp_bds.write_text("<bds/>\n")
        comp_bds.chmod(0o600)
        comp_fw.write_text("#!/bin/sh\n")
        comp_fw.chmod(0o700)
        self.bds_path.write_text("<bds>stock</bds>\n")
        self.fw_path.write_text("#!/bin/sh\n# stock\n")

        staged_bds = self.feature / "BdsConfiguration.xml"
        staged_fw = self.feature / "jci-fw.sh"
        orig_bds = self.orig_dir / "BdsConfiguration.xml"
        orig_fw = self.orig_dir / "jci-fw.sh"

        def reset_aa(cp_on=False, link=True):
            self.target.write_bytes(XML)
            for name in (
                "wireless-ready",
                "wireless-ack",
                "wireless-go",
                "wireless-original.xml",
                "wireless.on",
                "aa-wireless.on",
                "BdsConfiguration.xml",
                "jci-fw.sh",
            ):
                p = self.feature / name
                if p.exists() or p.is_symlink():
                    p.unlink()
            if self.orig_dir.is_symlink():
                self.orig_dir.unlink()
            elif self.orig_dir.exists():
                shutil.rmtree(self.orig_dir)
            self.mount_log.unlink(missing_ok=True)
            self.umount_log.unlink(missing_ok=True)
            (self.feature / "wireless-applied").write_text("0\n")
            (self.feature / "aa-wireless.on").write_text("1\n")
            if cp_on:
                (self.feature / "wireless.on").write_text("1\n")
            if link:
                staged_bds.symlink_to(comp_bds)
                staged_fw.symlink_to(comp_fw)

        # 1) Independent Wireless AA (aa-wireless.on only, no wireless.on):
        #    rewrites only uiIAPRestartChargingThreshold=101 (preserving bWifiSupport/bOOBSupport),
        #    sets wireless-applied=0, and bind-mounts composed BdsConfiguration.xml + jci-fw.sh.
        reset_aa(cp_on=False)
        res = self.run_helper()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_released(0)
        self.assertEqual(
            self.target.read_bytes(),
            XML.replace(
                b"<name>uiIAPRestartChargingThreshold</name><value>90</value>",
                b"<name>uiIAPRestartChargingThreshold</name><value>101</value>",
            ),
        )
        self.assertTrue(orig_bds.is_file() and orig_bds.stat().st_size == 0)
        self.assertTrue(orig_fw.is_file() and orig_fw.stat().st_size == 0)
        mounts = self.mount_log.read_text().splitlines()
        self.assertIn(f"-n -o bind {self.bds_path} {orig_bds}", mounts)
        self.assertIn(f"-n -o bind {comp_bds} {self.bds_path}", mounts)
        self.assertIn(f"-n -o bind {self.fw_path} {orig_fw}", mounts)
        self.assertIn(f"-n -o bind {comp_fw} {self.fw_path}", mounts)

        # 2) Coexistence mode (wireless.on + aa-wireless.on):
        #    rewrites devmgr_config_edit.xml AND bind-mounts composed BdsConfiguration.xml + jci-fw.sh.
        reset_aa(cp_on=True)
        res2 = self.run_helper()
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assert_released(1)
        self.assertIn(
            b"<config><name>bWifiSupport</name><value>TRUE</value></config>",
            self.target.read_bytes(),
        )
        self.assertTrue(orig_bds.is_file())
        self.assertTrue(orig_fw.is_file())

        # 3) Symlink target inputs are refused cleanly.
        reset_aa(cp_on=False)
        bds_real = self.root / "bds_real.xml"
        fw_real = self.root / "fw_real.sh"
        bds_real.write_text("<bds/>\n")
        fw_real.write_text("#!/bin/sh\n")
        self.bds_path.unlink()
        self.fw_path.unlink()
        self.bds_path.symlink_to(bds_real)
        self.fw_path.symlink_to(fw_real)
        r_sym = self.run_helper()
        self.assertEqual(r_sym.returncode, 0, r_sym.stderr)
        self.assert_released(0)
        self.assertFalse(self.mount_log.exists())

        # 4) Wrong composed mode (0644 for XML, 0600 for sh) fails closed.
        reset_aa(cp_on=False)
        self.bds_path.unlink()
        self.fw_path.unlink()
        self.bds_path.write_text("<bds>stock</bds>\n")
        self.fw_path.write_text("#!/bin/sh\n# stock\n")
        comp_bds.chmod(0o644)
        comp_fw.chmod(0o600)
        r_badmode = self.run_helper()
        self.assertEqual(r_badmode.returncode, 0, r_badmode.stderr)
        self.assert_released(0)
        self.assertFalse(self.mount_log.exists())
        comp_bds.chmod(0o600)
        comp_fw.chmod(0o700)

        # 5) Mount failure cleans up orig aliases cleanly.
        reset_aa(cp_on=False)
        self.mount_stub.write_text("#!/bin/sh\nexit 1\n")
        self.mount_stub.chmod(0o700)
        r_mfail = self.run_helper()
        self.assertEqual(r_mfail.returncode, 0, r_mfail.stderr)
        self.assert_released(0)
        self.assertFalse(orig_bds.exists())
        self.assertFalse(orig_fw.exists())

    def test_prepare_aa_wireless_bind_mounts_composed_wl128x(self):
        pkg_id = "a" * 64
        pkg_dir = self.composed_root / pkg_id
        pkg_dir.mkdir(mode=0o700)
        composed_fw = pkg_dir / "wl128x-fw-4-sr.bin"
        composed_fw.write_bytes(b"\xaa" * 64)
        composed_fw.chmod(0o600)
        self.wf_path.write_bytes(b"\x55" * 64)
        self.wf_path.chmod(0o644)

        staged_link = self.feature / "wl128x-fw-4-sr.bin"
        orig_alias = self.orig_dir / "wl128x-fw-4-sr.bin"

        def reset_run(aa_on=True, cp_on=False):
            self.target.write_bytes(XML)
            for name in (
                "wireless-ready",
                "wireless-original.xml",
                "wireless-ack",
                "wireless-go",
                "wireless.on",
                "aa-wireless.on",
                "wl128x-fw-4-sr.bin",
            ):
                p = self.feature / name
                if p.exists() or p.is_symlink():
                    p.unlink()
            if self.orig_dir.is_symlink():
                self.orig_dir.unlink()
            elif self.orig_dir.exists():
                shutil.rmtree(self.orig_dir)
            self.mount_log.unlink(missing_ok=True)
            self.umount_log.unlink(missing_ok=True)
            (self.feature / "wireless-applied").write_text("0\n")
            if aa_on:
                (self.feature / "aa-wireless.on").write_text("1\n")
            if cp_on:
                (self.feature / "wireless.on").write_text("1\n")

        # 1) Wireless AA enabled + canonical 64-hex composed 0600 firmware -> preserves
        #    0-byte orig alias in private 0700 /tmp/open-connect-orig then bind-mounts
        #    composed firmware with 0 tmpfs copy.
        reset_run(aa_on=True, cp_on=False)
        staged_link.symlink_to(composed_fw)
        r = self.run_helper()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assert_released(0)
        self.assertTrue(staged_link.is_symlink())
        self.assertEqual(self.orig_dir.stat().st_mode & 0o777, 0o700)
        self.assertTrue(orig_alias.is_file())
        self.assertEqual(orig_alias.stat().st_size, 0)
        mounts = self.mount_log.read_text().splitlines()
        self.assertIn(f"-n -o bind {self.wf_path} {orig_alias}", mounts)
        self.assertIn(f"-n -o bind {composed_fw} {self.wf_path}", mounts)
        self.assertLess(
            mounts.index(f"-n -o bind {self.wf_path} {orig_alias}"),
            mounts.index(f"-n -o bind {composed_fw} {self.wf_path}"),
        )

        # 2) Wireless CarPlay-only (wireless.on without aa-wireless.on) -> leaves wl128x untouched.
        reset_run(aa_on=False, cp_on=True)
        staged_link.symlink_to(composed_fw)
        r_cp = self.run_helper()
        self.assertEqual(r_cp.returncode, 0, r_cp.stderr)
        self.assert_released(1)
        self.assertFalse(self.mount_log.exists())

        # 3) Missing or non-symlink feature/wl128x-fw-4-sr.bin fails closed.
        reset_run(aa_on=True)
        r_miss = self.run_helper()
        self.assertEqual(r_miss.returncode, 0, r_miss.stderr)
        self.assertFalse(self.mount_log.exists())

        reset_run(aa_on=True)
        staged_link.write_bytes(b"regular-not-symlink")
        staged_link.chmod(0o600)
        r_reg = self.run_helper()
        self.assertEqual(r_reg.returncode, 0, r_reg.stderr)
        self.assertFalse(self.mount_log.exists())

        # 4) Non-64-hex package directory and path outside composed/ fail closed.
        bad_pkg = self.composed_root / "not-64-hex"
        bad_pkg.mkdir(mode=0o700)
        bad_fw = bad_pkg / "wl128x-fw-4-sr.bin"
        bad_fw.write_bytes(b"\xaa" * 64)
        bad_fw.chmod(0o600)
        reset_run(aa_on=True)
        staged_link.symlink_to(bad_fw)
        r_badpkg = self.run_helper()
        self.assertEqual(r_badpkg.returncode, 0, r_badpkg.stderr)
        self.assertFalse(self.mount_log.exists())

        outside = self.root / "outside-fw.bin"
        outside.write_bytes(b"\xaa" * 64)
        outside.chmod(0o600)
        reset_run(aa_on=True)
        staged_link.symlink_to(outside)
        r_out = self.run_helper()
        self.assertEqual(r_out.returncode, 0, r_out.stderr)
        self.assertFalse(self.mount_log.exists())

        # 5) Wrong mode (0644 instead of 0600) fails closed.
        reset_run(aa_on=True)
        composed_fw.chmod(0o644)
        staged_link.symlink_to(composed_fw)
        r_mode = self.run_helper()
        self.assertEqual(r_mode.returncode, 0, r_mode.stderr)
        self.assertFalse(self.mount_log.exists())
        composed_fw.chmod(0o600)

        # 6) Symlink target at /lib/firmware/.../wl128x-fw-4-sr.bin fails closed.
        reset_run(aa_on=True)
        real_wf = self.root / "real_wl128x.bin"
        real_wf.write_bytes(b"\x55" * 64)
        self.wf_path.unlink()
        self.wf_path.symlink_to(real_wf)
        staged_link.symlink_to(composed_fw)
        r_sym = self.run_helper()
        self.assertEqual(r_sym.returncode, 0, r_sym.stderr)
        self.assertFalse(self.mount_log.exists())

        # 7) Pre-existing non-0700 or symlinked /tmp/open-connect-orig fails closed.
        reset_run(aa_on=True)
        self.wf_path.unlink()
        self.wf_path.write_bytes(b"\x55" * 64)
        staged_link.symlink_to(composed_fw)
        self.orig_dir.mkdir(mode=0o755)
        self.orig_dir.chmod(0o755)
        r_badmode = self.run_helper()
        self.assertEqual(r_badmode.returncode, 0, r_badmode.stderr)
        self.assertFalse(self.mount_log.exists())

        reset_run(aa_on=True)
        real_od = self.root / "real_od"
        real_od.mkdir(mode=0o700)
        self.orig_dir.symlink_to(real_od)
        staged_link.symlink_to(composed_fw)
        r_symod = self.run_helper()
        self.assertEqual(r_symod.returncode, 0, r_symod.stderr)
        self.assertFalse(self.mount_log.exists())

        # 8) Second bind-mount failure rolls back alias via umount + rm + rmdir cleanly.
        reset_run(aa_on=True)
        staged_link.symlink_to(composed_fw)
        self.mount_stub.write_text(
            "#!/bin/sh\n"
            f'case "$*" in *{shlex.quote(str(orig_alias))}) printf "%s\\n" "$*" >> {shlex.quote(str(self.mount_log))}; exit 0;; esac\n'
            "exit 1\n"
        )
        self.mount_stub.chmod(0o700)
        r_mfail = self.run_helper()
        self.assertEqual(r_mfail.returncode, 0, r_mfail.stderr)
        self.assert_released(0)
        self.assertTrue(staged_link.is_symlink())
        self.assertFalse(orig_alias.exists())
        self.assertFalse(self.orig_dir.exists())
        self.assertIn(f"-n {orig_alias}", self.umount_log.read_text())

    def test_wired_only_mode_updates_charging_threshold_without_wireless_changes(self):
        # wireless=0, aa-wireless=0: no wireless.on, no aa-wireless.on.
        (self.feature / "wireless.on").unlink()
        for board_xml in (XML, XML.replace(b">FALSE<", b">TRUE<")):
            with self.subTest(wcp=b">TRUE<" in board_xml):
                for name in (
                    "wireless-ready",
                    "wireless-ack",
                    "wireless-go",
                    "wireless-original.xml",
                    "wireless-new.xml",
                    "wireless-applied",
                    "wireless-applied.next",
                ):
                    (self.feature / name).unlink(missing_ok=True)
                (self.feature / "wireless-applied").write_text("0\n")
                self.target.write_bytes(board_xml)
                for p in self.tcp_sysctls:
                    p.unlink(missing_ok=True)
                self.mount_log.unlink(missing_ok=True)
                res = self.run_helper()
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assert_released(0)
                self.assertEqual(
                    self.target.read_bytes(),
                    board_xml.replace(
                        b"<name>uiIAPRestartChargingThreshold</name><value>90</value>",
                        b"<name>uiIAPRestartChargingThreshold</name><value>101</value>",
                    ),
                )
                for p in self.tcp_sysctls:
                    self.assertFalse(p.exists())
                self.assertFalse(self.mount_log.exists())
        # CRLF preservation on uiIAPRestartChargingThreshold.
        crlf_xml = XML.replace(
            b"<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>\n",
            b"<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>\r\n",
        )
        for name in (
            "wireless-ready",
            "wireless-ack",
            "wireless-go",
            "wireless-original.xml",
            "wireless-new.xml",
            "wireless-applied",
            "wireless-applied.next",
        ):
            (self.feature / name).unlink(missing_ok=True)
        (self.feature / "wireless-applied").write_text("0\n")
        self.target.write_bytes(crlf_xml)
        r_crlf = self.run_helper()
        self.assertEqual(r_crlf.returncode, 0, r_crlf.stderr)
        self.assert_released(0)
        self.assertIn(
            b"<config><name>uiIAPRestartChargingThreshold</name><value>101</value></config>\r\n",
            self.target.read_bytes(),
        )
        # Non-fatal prepare_devmgr failure in wired-only mode leaves target untouched and releases SM.
        bad_xml = XML.replace(b"<value>90</value>", b"<value>bad</value>")
        for name in (
            "wireless-ready",
            "wireless-ack",
            "wireless-go",
            "wireless-original.xml",
            "wireless-new.xml",
            "wireless-applied",
            "wireless-applied.next",
        ):
            (self.feature / name).unlink(missing_ok=True)
        (self.feature / "wireless-applied").write_text("0\n")
        self.target.write_bytes(bad_xml)
        r_w0_bad = self.run_helper()
        self.assertEqual(r_w0_bad.returncode, 0, r_w0_bad.stderr)
        self.assert_released(0)
        self.assertEqual(self.target.read_bytes(), bad_xml)

    def test_aa_only_nonfatal_devmgr_failure_and_applied_policy_threshold_checks(self):
        # 1) wireless=0, aa-wireless=1: failing prepare_devmgr must NOT abort prepare_aa_wireless/tune_wireless.
        pkg_dir = self.composed_root / ("d" * 64)
        pkg_dir.mkdir(mode=0o700, exist_ok=True)
        comp_bds = pkg_dir / "BdsConfiguration.xml"
        comp_bds.write_text("<bds/>\n")
        comp_bds.chmod(0o600)
        self.bds_path.write_text("<bds>stock</bds>\n")
        staged_bds = self.feature / "BdsConfiguration.xml"
        if staged_bds.exists() or staged_bds.is_symlink():
            staged_bds.unlink()
        staged_bds.symlink_to(comp_bds)
        self.mount_log.unlink(missing_ok=True)
        (self.feature / "wireless.on").unlink(missing_ok=True)
        (self.feature / "aa-wireless.on").write_text("1\n")
        bad_xml = XML.replace(b"<value>90</value>", b"<value>bad</value>")
        self.target.write_bytes(bad_xml)
        for p in self.tcp_sysctls:
            p.unlink(missing_ok=True)
        res = self.run_helper()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_released(0)
        self.assertEqual(self.target.read_bytes(), bad_xml)
        self.assertIn(
            f"-n -o bind {comp_bds} {self.bds_path}",
            self.mount_log.read_text().splitlines(),
        )
        self.assertEqual(self.tcp_ll.read_text(), "1\n")
        self.assertEqual(self.tcp_rm.read_text(), "4096 262144 1048576\n")
        self.assertEqual(self.tcp_wm.read_text(), "4096 65536 770048\n")
        self.assertEqual(self.tcp_ssai.read_text(), "0\n")
        self.assertEqual(self.tcp_tdup.read_text(), "1\n")
        self.assertEqual(self.tcp_tlin.read_text(), "1\n")
        self.assertEqual(self.tcp_nms.read_text(), "1\n")
        self.assertEqual(self.irq55_aff.read_text(), "2\n")
        self.assertEqual(self.irq38_aff.read_text(), "2\n")
        self.assertEqual(self.irq44_aff.read_text(), "2\n")
        staged_bds.unlink()

        # 2) wireless=1: applied_policy() must reject unrewritten/missing/duplicate threshold
        #    even when bWifiSupport=TRUE and bOOBSupport=TRUE (e.g. factory WCP XML).
        wcp_xml = XML.replace(b">FALSE<", b">TRUE<")
        (self.feature / "aa-wireless.on").unlink(missing_ok=True)
        (self.feature / "wireless.on").write_text("1\n")
        orig_master, orig_master_bytes = self.originals[0]
        try:
            orig_master.write_text("tampered master\n")
            for bad_wcp in (
                wcp_xml,
                wcp_xml.replace(
                    b"<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>\n",
                    b"",
                ),
                wcp_xml.replace(b"<value>90</value>", b"<value>101</value>")
                + b"<config><name>uiIAPRestartChargingThreshold</name><value>101</value></config>\n",
            ):
                for name in (
                    "wireless-ready",
                    "wireless-ack",
                    "wireless-go",
                    "wireless-original.xml",
                    "wireless-new.xml",
                    "wireless-applied",
                    "wireless-applied.next",
                ):
                    (self.feature / name).unlink(missing_ok=True)
                (self.feature / "wireless-applied").write_text("0\n")
                self.target.write_bytes(bad_wcp)
                r = self.run_helper()
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assert_released(0)
                self.assertEqual(self.target.read_bytes(), bad_wcp)
        finally:
            orig_master.write_bytes(orig_master_bytes)

    def test_charging_threshold_malformed_missing_duplicate_or_bad_mode_refuses(self):
        awk_path = str(self.feature / "wireless-device.awk")
        busybox = shutil.which("busybox")
        awk_cmd = [busybox, "awk"] if busybox else ["awk"]
        for bad_xml in (
            XML.replace(
                b"<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>\n",
                b"",
            ),
            XML.replace(b"<value>90</value>", b"<value>bad</value>"),
            XML + b"<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>\n",
        ):
            for mode in ("0", "1"):
                r = subprocess.run(
                    [*awk_cmd, "-v", f"wireless={mode}", "-v", "hud_nav=0", "-f", awk_path],
                    input=bad_xml,
                    capture_output=True,
                    timeout=5,
                )
                self.assertNotEqual(r.returncode, 0)
        # Missing or invalid wireless or hud_nav mode variable must refuse.
        for extra in (
            [],
            ["-v", "wireless=0"],
            ["-v", "hud_nav=0"],
            ["-v", "wireless=2", "-v", "hud_nav=0"],
            ["-v", "wireless=0", "-v", "hud_nav=2"],
        ):
            r = subprocess.run(
                [*awk_cmd, *extra, "-f", awk_path],
                input=XML,
                capture_output=True,
                timeout=5,
            )
            self.assertNotEqual(r.returncode, 0)

    def test_hud_nav_enables_navi_supported_with_or_without_wireless(self):
        for wl_on in (False, True):
            with self.subTest(wireless=wl_on):
                self.setUp()
                if not wl_on:
                    (self.feature / "wireless.on").unlink()
                (self.feature / "hud-nav.on").write_text("1\n")
                result = self.run_helper()
                self.assertEqual(result.returncode, 0, result.stderr)
                out = self.target.read_bytes()
                self.assertIn(
                    b"<config><name>NaviSupported</name><value>TRUE</value></config>", out
                )
                self.assertIn(b"<config><name>NaviCompId</name><value>21845</value></config>", out)
                self.assertIn(
                    b"<config><name>NativeNaviSupported</name><value>FALSE</value></config>", out
                )
                if wl_on:
                    self.assertIn(
                        b"<config><name>bWifiSupport</name><value>TRUE</value></config>", out
                    )
                    self.assert_released(1)
                else:
                    self.assertIn(
                        b"<config><name>bWifiSupport</name><value>FALSE</value></config>", out
                    )
                    self.assert_released(0)

        # Missing, malformed (including partial tag), or duplicate NaviSupported must refuse
        # in both hud_nav=0 and hud_nav=1 modes.
        awk_path = str(self.feature / "wireless-device.awk")
        busybox = shutil.which("busybox")
        awk_cmd = [busybox, "awk"] if busybox else ["awk"]
        for bad_xml in (
            XML.replace(b"<config><name>NaviSupported</name><value>FALSE</value></config>\n", b""),
            XML.replace(
                b"<config><name>NaviSupported</name><value>FALSE</value></config>",
                b"<config><name>NaviSupported</name><value>MAYBE</value></config>",
            ),
            XML.replace(
                b"<config><name>NaviSupported</name><value>FALSE</value></config>",
                b"<config><name>NaviSupported<value>FALSE</value></config>",
            ),
            XML + b"<config><name>NaviSupported</name><value>FALSE</value></config>\n",
            XML.replace(b"<config><name>NaviCompId</name><value>0x5555</value></config>\n", b""),
            XML.replace(
                b"<config><name>NaviCompId</name><value>0x5555</value></config>",
                b"<config><name>NaviCompId</name><value>BAD</value></config>",
            ),
            XML + b"<config><name>NaviCompId</name><value>0x5555</value></config>\n",
        ):
            for hn in ("0", "1"):
                r = subprocess.run(
                    [*awk_cmd, "-v", "wireless=0", "-v", f"hud_nav={hn}", "-f", awk_path],
                    input=bad_xml,
                    capture_output=True,
                    timeout=5,
                )
                self.assertNotEqual(r.returncode, 0)

        # applied_policy() must reject wireless-applied=1 when hud-nav.on is set
        # but NaviSupported remains FALSE (e.g. prepare_devmgr skipped/failed).
        self.setUp()
        (self.feature / "hud-nav.on").write_text("1\n")
        self.target.write_bytes(
            XML.replace(
                b"<name>bWifiSupport</name><value>FALSE</value>",
                b"<name>bWifiSupport</name><value>TRUE</value>",
            )
            .replace(
                b"<name>bOOBSupport</name><value>FALSE</value>",
                b"<name>bOOBSupport</name><value>TRUE</value>",
            )
            .replace(
                b"<name>uiIAPRestartChargingThreshold</name><value>90</value>",
                b"<name>uiIAPRestartChargingThreshold</name><value>101</value>",
            )
        )
        # Force prepare_devmgr to fail before mv by pre-creating wireless-original.xml
        (self.feature / "wireless-original.xml").write_text("blocker\n")
        r_mismatch = self.run_helper()
        self.assertEqual(r_mismatch.returncode, 0, r_mismatch.stderr)
        self.assert_released(0)

        # applied_policy() must also reject NaviSupported=TRUE when NaviCompId is still 0x5555.
        self.setUp()
        (self.feature / "hud-nav.on").write_text("1\n")
        self.target.write_bytes(
            XML.replace(
                b"<name>bWifiSupport</name><value>FALSE</value>",
                b"<name>bWifiSupport</name><value>TRUE</value>",
            )
            .replace(
                b"<name>bOOBSupport</name><value>FALSE</value>",
                b"<name>bOOBSupport</name><value>TRUE</value>",
            )
            .replace(
                b"<name>NaviSupported</name><value>FALSE</value>",
                b"<name>NaviSupported</name><value>TRUE</value>",
            )
            .replace(
                b"<name>uiIAPRestartChargingThreshold</name><value>90</value>",
                b"<name>uiIAPRestartChargingThreshold</name><value>101</value>",
            )
        )
        (self.feature / "wireless-original.xml").write_text("blocker\n")
        r_navid = self.run_helper()
        self.assertEqual(r_navid.returncode, 0, r_navid.stderr)
        self.assert_released(0)

    def test_region_specific_devmgr_master_pin_matrix(self):
        """wireless.sh accepts EU 324A and ADR 333A with EU/ADR master digest and refuses cross-region swaps."""
        raw_src = (ROOT / "cmu/installer/wireless.sh").read_text()
        self.assertIn(
            "54edd9874f89fd7fa497f9a07f1bdb4af4e0ce1f0805f030f827568ff10c99d2",
            raw_src,
        )
        eu_master = self.root / "master_eu"
        eu_master.write_text("synthetic original eu_adr master\n")
        eu_sha = hashlib.sha256(eu_master.read_bytes()).hexdigest()
        patched = self.script.read_text().replace(
            "54edd9874f89fd7fa497f9a07f1bdb4af4e0ce1f0805f030f827568ff10c99d2",
            eu_sha,
        )
        self.script.write_text(patched)
        master_path = self.originals[0][0]
        na_bytes = self.originals[0][1]

        # EU 74.00.324A & ADR 74.00.333A succeed with EU/ADR master bytes and fail with NA master bytes.
        for ver, flavor in (
            ("MAZ_CMU-150_74.00.324", "cmu150_EU"),
            ("MAZ_CMU-150_74.00.333", "cmu150_ADR"),
        ):
            with self.subTest(region=flavor):
                self.version_ini.write_text(
                    f'JCI_SW_VER="{ver}"\nJCI_SW_VER_PATCH="A"\nJCI_SW_FLAVOR="{flavor}"\n'
                )
                # 1) Matching EU/ADR master succeeds
                master_path.write_bytes(eu_master.read_bytes())
                self.target.write_bytes(XML)
                for fn in (
                    "wireless-ready",
                    "wireless-applied",
                    "wireless-original.xml",
                    "wireless-new.xml",
                    "wireless-ack",
                    "wireless-go",
                ):
                    (self.feature / fn).unlink(missing_ok=True)
                r_ok = self.run_helper()
                self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
                self.assert_released(1)

                # 2) Swapping NA master bytes onto EU/ADR fails closed!
                master_path.write_bytes(na_bytes)
                self.target.write_bytes(XML)
                for fn in (
                    "wireless-ready",
                    "wireless-applied",
                    "wireless-original.xml",
                    "wireless-new.xml",
                    "wireless-ack",
                    "wireless-go",
                ):
                    (self.feature / fn).unlink(missing_ok=True)
                r_bad = self.run_helper()
                self.assertEqual(r_bad.returncode, 0, r_bad.stderr)
                self.assert_released(0)

        # 3) NA 74.00.324A with EU/ADR master bytes fails closed!
        self.version_ini.write_text(
            'JCI_SW_VER="MAZ_CMU-150_74.00.324"\nJCI_SW_VER_PATCH="A"\nJCI_SW_FLAVOR="cmu150_NA"\n'
        )
        master_path.write_bytes(eu_master.read_bytes())
        self.target.write_bytes(XML)
        for fn in (
            "wireless-ready",
            "wireless-applied",
            "wireless-original.xml",
            "wireless-new.xml",
            "wireless-ack",
            "wireless-go",
        ):
            (self.feature / fn).unlink(missing_ok=True)
        r_na_bad = self.run_helper()
        self.assertEqual(r_na_bad.returncode, 0, r_na_bad.stderr)
        self.assert_released(0)

        # 4) Mismatched tuples (ADR on 324, NA on 333, EU on 333) fail closed!
        for bad_ver, bad_flavor in (
            ("MAZ_CMU-150_74.00.324", "cmu150_ADR"),
            ("MAZ_CMU-150_74.00.333", "cmu150_NA"),
            ("MAZ_CMU-150_74.00.333", "cmu150_EU"),
        ):
            with self.subTest(bad_tuple=(bad_ver, bad_flavor)):
                self.version_ini.write_text(
                    f'JCI_SW_VER="{bad_ver}"\nJCI_SW_VER_PATCH="A"\nJCI_SW_FLAVOR="{bad_flavor}"\n'
                )
                master_path.write_bytes(
                    na_bytes if bad_flavor == "cmu150_NA" else eu_master.read_bytes()
                )
                self.target.write_bytes(XML)
                for fn in (
                    "wireless-ready",
                    "wireless-applied",
                    "wireless-original.xml",
                    "wireless-new.xml",
                    "wireless-ack",
                    "wireless-go",
                ):
                    (self.feature / fn).unlink(missing_ok=True)
                r_ver = self.run_helper()
                self.assertEqual(r_ver.returncode, 0, r_ver.stderr)
                self.assert_released(0)

        # 5) Missing or symlinked /jci/version.ini fails closed!
        self.version_ini.unlink()
        master_path.write_bytes(na_bytes)
        self.target.write_bytes(XML)
        for fn in (
            "wireless-ready",
            "wireless-applied",
            "wireless-original.xml",
            "wireless-new.xml",
            "wireless-ack",
            "wireless-go",
        ):
            (self.feature / fn).unlink(missing_ok=True)
        self.assertEqual(self.run_helper().returncode, 0)
        self.assert_released(0)

        real_ini = self.root / "version-real.ini"
        real_ini.write_text(
            'JCI_SW_VER="MAZ_CMU-150_74.00.324"\nJCI_SW_VER_PATCH="A"\nJCI_SW_FLAVOR="cmu150_NA"\n'
        )
        self.version_ini.symlink_to(real_ini)
        self.target.write_bytes(XML)
        for fn in (
            "wireless-ready",
            "wireless-applied",
            "wireless-original.xml",
            "wireless-new.xml",
            "wireless-ack",
            "wireless-go",
        ):
            (self.feature / fn).unlink(missing_ok=True)
        self.assertEqual(self.run_helper().returncode, 0)
        self.assert_released(0)

    def read_devmgr_status(self) -> dict[str, str]:
        status_path = self.root / "devmgr-status"
        tmp_path = self.root / "devmgr-status.tmp"
        self.assertTrue(status_path.is_file() and not status_path.is_symlink())
        self.assertFalse(tmp_path.exists() or tmp_path.is_symlink())
        self.assertEqual(status_path.stat().st_mode & 0o777, 0o600)
        raw = status_path.read_text()
        self.assertTrue(raw.endswith("\n"))
        lines = raw.splitlines()
        self.assertEqual(len(lines), 1, raw)
        self.assertLess(len(raw.encode()), 512)
        return dict(tok.split("=", 1) for tok in lines[0].split())

    def _reset_wireless_run(self) -> None:
        self.target.write_bytes(XML)
        for fn in (
            "wireless-ready",
            "wireless-applied",
            "wireless-applied.next",
            "wireless-original.xml",
            "wireless-new.xml",
            "wireless-ack",
            "wireless-go",
            "ap_profiles.xml",
            "start_wifi.sh",
            "BdsConfiguration.xml",
            "jci-fw.sh",
            "wl128x-fw-4-sr.bin",
            "wireless.on",
            "aa-wireless.on",
            "hud-nav.on",
        ):
            p = self.feature / fn
            if p.exists() or p.is_symlink():
                p.unlink()
        if self.orig_dir.is_symlink():
            self.orig_dir.unlink()
        elif self.orig_dir.exists():
            shutil.rmtree(self.orig_dir)
        for p in (self.mount_log, self.umount_log, *self.tcp_sysctls):
            p.unlink(missing_ok=True)
        (self.feature / "wireless-applied").write_text("0\n")

    def test_devmgr_status_normal_and_wireless_off_paths(self):
        # 1) Normal wireless=1 with composed bind-mounts succeeding.
        pkg_dir = self.composed_root / ("e" * 64)
        pkg_dir.mkdir(mode=0o700)
        comp_ap = pkg_dir / "ap_profiles.xml"
        comp_sw = pkg_dir / "start_wifi.sh"
        comp_ap.write_text("<AP_PROFILES/>\n")
        comp_ap.chmod(0o600)
        comp_sw.write_text("#!/bin/sh\n")
        comp_sw.chmod(0o700)
        self.ap_path.write_text("<AP_PROFILES>stock</AP_PROFILES>\n")
        self.sw_path.write_text("#!/bin/sh\n")
        (self.feature / "ap_profiles.xml").symlink_to(comp_ap)
        (self.feature / "start_wifi.sh").symlink_to(comp_sw)

        res = self.run_helper()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stderr, "")
        self.assert_released(1)
        st = self.read_devmgr_status()
        self.assertEqual(st["status"], "ok")
        self.assertEqual(st["reason"], "ok")
        self.assertEqual(st["wireless"], "1")
        self.assertEqual(st["aa_wireless"], "0")
        self.assertEqual(st["hud_nav"], "0")
        self.assertEqual(st["applied"], "1")
        self.assertEqual(st["step"], "done")
        self.assertEqual(st["devmgr"], "ok")
        self.assertEqual(st["aa_prep"], "0")
        self.assertEqual(st["tune"], "1")
        self.assertEqual(st["bind_ok"], "ap_profiles.xml,start_wifi.sh")
        self.assertEqual(st["bind_fail"], "none")

        # 2) Normal wireless=0 (wired-only, hud-nav=1): succeeds with reason=wireless_off.
        self._reset_wireless_run()
        (self.feature / "hud-nav.on").write_text("1\n")
        res_off = self.run_helper()
        self.assertEqual(res_off.returncode, 0, res_off.stderr)
        self.assertEqual(res_off.stderr, "")
        self.assert_released(0)
        st_off = self.read_devmgr_status()
        self.assertEqual(st_off["status"], "ok")
        self.assertEqual(st_off["reason"], "wireless_off")
        self.assertEqual(st_off["wireless"], "0")
        self.assertEqual(st_off["hud_nav"], "1")
        self.assertEqual(st_off["applied"], "0")
        self.assertEqual(st_off["step"], "done")
        self.assertEqual(st_off["devmgr"], "ok")
        self.assertEqual(st_off["tune"], "0")
        self.assertEqual(st_off["bind_ok"], "none")
        self.assertEqual(st_off["bind_fail"], "none")

    def test_devmgr_status_fail_open_paths_and_symlink_safety(self):
        # 1) wireless=0 fail-open when prepare_devmgr fails (awk_rewrite), while aa_wireless continues.
        pkg_dir = self.composed_root / ("f" * 64)
        pkg_dir.mkdir(mode=0o700)
        comp_bds = pkg_dir / "BdsConfiguration.xml"
        comp_bds.write_text("<bds/>\n")
        comp_bds.chmod(0o600)
        self.bds_path.write_text("<bds>stock</bds>\n")
        self._reset_wireless_run()
        (self.feature / "aa-wireless.on").write_text("1\n")
        (self.feature / "BdsConfiguration.xml").symlink_to(comp_bds)
        self.target.write_bytes(XML.replace(b"<value>90</value>", b"<value>bad</value>"))
        r_w0 = self.run_helper()
        self.assertEqual(r_w0.returncode, 0, r_w0.stderr)
        self.assert_released(0)
        st_w0 = self.read_devmgr_status()
        self.assertEqual(st_w0["status"], "fail_open")
        self.assertEqual(st_w0["reason"], "wireless_off_devmgr_fail")
        self.assertEqual(st_w0["wireless"], "0")
        self.assertEqual(st_w0["aa_wireless"], "1")
        self.assertEqual(st_w0["applied"], "0")
        self.assertEqual(st_w0["step"], "done")
        self.assertEqual(st_w0["devmgr"], "fail:awk_rewrite")
        self.assertEqual(st_w0["aa_prep"], "1")
        self.assertEqual(st_w0["tune"], "1")
        self.assertEqual(st_w0["bind_ok"], "BdsConfiguration.xml")
        self.assertEqual(st_w0["bind_fail"], "none")

        # 2) wireless=1 fail-open when prepare_devmgr pin_master fails (skips aa_prep/tune).
        self._reset_wireless_run()
        (self.feature / "wireless.on").write_text("1\n")
        master_path, master_orig = self.originals[0]
        try:
            master_path.write_text("tampered\n")
            r_w1 = self.run_helper()
            self.assertEqual(r_w1.returncode, 0, r_w1.stderr)
            self.assert_released(0)
            st_w1 = self.read_devmgr_status()
            self.assertEqual(st_w1["status"], "fail_open")
            self.assertEqual(st_w1["reason"], "devmgr_fail")
            self.assertEqual(st_w1["wireless"], "1")
            self.assertEqual(st_w1["applied"], "0")
            self.assertEqual(st_w1["step"], "done")
            self.assertEqual(st_w1["devmgr"], "fail:pin_master")
            self.assertEqual(st_w1["aa_prep"], "0")
            self.assertEqual(st_w1["tune"], "0")
        finally:
            master_path.write_bytes(master_orig)

        # 3) Early setup error fail-open before worker launch (pre-existing wireless-ack).
        self._reset_wireless_run()
        (self.feature / "wireless.on").write_text("1\n")
        (self.feature / "wireless-ack").write_text("stale\n")
        r_setup = self.run_helper()
        self.assertEqual(r_setup.returncode, 0, r_setup.stderr)
        self.assert_released(0)
        st_setup = self.read_devmgr_status()
        self.assertEqual(st_setup["status"], "fail_open")
        self.assertEqual(st_setup["reason"], "setup_error")
        self.assertEqual(st_setup["applied"], "0")
        self.assertEqual(st_setup["step"], "fifo_check")
        self.assertEqual(st_setup["devmgr"], "skipped")

        # 4) Truncated /proc/$worker/stat setup error records step=worker_stat.
        self._reset_wireless_run()
        (self.feature / "wireless.on").write_text("1\n")
        saved_script = self.script.read_text()
        try:
            lines = saved_script.splitlines(keepends=True)
            matches = [
                i
                for i, line in enumerate(lines)
                if line.startswith(("read -r process_stat", "process_stat=$("))
            ]
            self.assertEqual(len(matches), 1)
            lines[matches[0]] = 'process_stat="$worker (worker) S $$"\n'
            self.script.write_text("".join(lines))
            r_stat = self.run_helper()
            self.assertEqual(r_stat.returncode, 0, r_stat.stderr)
            self.assert_released(0)
            st_stat = self.read_devmgr_status()
            self.assertEqual(st_stat["status"], "fail_open")
            self.assertEqual(st_stat["reason"], "setup_error")
            self.assertEqual(st_stat["step"], "worker_stat")
            self.assertEqual(st_stat["devmgr"], "skipped")
        finally:
            self.script.write_text(saved_script)

        # 5) Symlinked devmgr-status is never overwritten, and wireless.sh still releases cleanly.
        self._reset_wireless_run()
        (self.feature / "wireless.on").write_text("1\n")
        outside = self.root / "outside-keep"
        outside.write_text("keep\n")
        status_path = self.root / "devmgr-status"
        status_tmp = self.root / "devmgr-status.tmp"
        status_path.unlink(missing_ok=True)
        status_path.symlink_to(outside)
        r_sym = self.run_helper()
        self.assertEqual(r_sym.returncode, 0, r_sym.stderr)
        self.assert_released(1)
        self.assertTrue(status_path.is_symlink())
        self.assertEqual(outside.read_text(), "keep\n")
        status_path.unlink()

        # 6) Symlinked devmgr-status.tmp is never overwritten or followed, and wireless.sh releases.
        self._reset_wireless_run()
        (self.feature / "wireless.on").write_text("1\n")
        outside_tmp = self.root / "outside-tmp-keep"
        outside_tmp.write_text("keep-tmp\n")
        status_tmp.unlink(missing_ok=True)
        status_tmp.symlink_to(outside_tmp)
        r_sym_tmp = self.run_helper()
        self.assertEqual(r_sym_tmp.returncode, 0, r_sym_tmp.stderr)
        self.assert_released(1)
        self.assertTrue(status_tmp.is_symlink())
        self.assertEqual(outside_tmp.read_text(), "keep-tmp\n")
        self.assertFalse(status_path.exists() or status_path.is_symlink())
        status_tmp.unlink()

        # 7) Pre-existing directory devmgr-status is preserved without leaking devmgr-status.tmp.
        self._reset_wireless_run()
        (self.feature / "wireless.on").write_text("1\n")
        status_path.mkdir(mode=0o700)
        (status_path / "keep").write_text("dir-keep\n")
        r_dir = self.run_helper()
        self.assertEqual(r_dir.returncode, 0, r_dir.stderr)
        self.assert_released(1)
        self.assertTrue(status_path.is_dir() and not status_path.is_symlink())
        self.assertEqual((status_path / "keep").read_text(), "dir-keep\n")
        self.assertFalse(status_tmp.exists() or status_tmp.is_symlink())
        shutil.rmtree(status_path)

        # 8) Failed printf inside write_status() cleans up devmgr-status.tmp and releases cleanly.
        self._reset_wireless_run()
        (self.feature / "wireless.on").write_text("1\n")
        try:
            patched = saved_script.replace(
                'printf \'%s\\n\' "$1" > "$S.tmp"',
                '{ printf \'%s\\n\' "$1"; false; } > "$S.tmp"',
                1,
            )
            self.assertNotEqual(patched, saved_script)
            self.script.write_text(patched)
            r_wfail = self.run_helper()
            self.assertEqual(r_wfail.returncode, 0, r_wfail.stderr)
            self.assert_released(1)
            self.assertFalse(status_tmp.exists() or status_tmp.is_symlink())
            self.assertFalse(status_path.exists() or status_path.is_symlink())
        finally:
            self.script.write_text(saved_script)

    def test_devmgr_status_records_bind_composed_mount_and_validation_failures(self):
        pkg_dir = self.composed_root / ("1" * 64)
        pkg_dir.mkdir(mode=0o700)
        comp_ap = pkg_dir / "ap_profiles.xml"
        comp_sw = pkg_dir / "start_wifi.sh"
        comp_fw = pkg_dir / "wl128x-fw-4-sr.bin"
        comp_ap.write_text("<AP_PROFILES/>\n")
        comp_ap.chmod(0o600)
        comp_sw.write_text("#!/bin/sh\n")
        comp_sw.chmod(0o700)
        comp_fw.write_bytes(b"\xaa" * 64)
        comp_fw.chmod(0o600)
        self.ap_path.write_text("<AP_PROFILES>stock</AP_PROFILES>\n")
        self.sw_path.write_text("#!/bin/sh\n")
        self.wf_path.write_bytes(b"\x55" * 64)

        # 1) First bind-mount failure (orig_mount) on tune_wireless targets.
        self._reset_wireless_run()
        (self.feature / "wireless.on").write_text("1\n")
        (self.feature / "ap_profiles.xml").symlink_to(comp_ap)
        (self.feature / "start_wifi.sh").symlink_to(comp_sw)
        self.mount_stub.write_text("#!/bin/sh\nexit 1\n")
        self.mount_stub.chmod(0o700)
        r_orig = self.run_helper()
        self.assertEqual(r_orig.returncode, 0, r_orig.stderr)
        self.assert_released(1)
        st_orig = self.read_devmgr_status()
        self.assertEqual(st_orig["status"], "degraded")
        self.assertEqual(st_orig["reason"], "bind_fail")
        self.assertEqual(st_orig["devmgr"], "ok")
        self.assertEqual(st_orig["applied"], "1")
        self.assertEqual(st_orig["bind_ok"], "none")
        self.assertEqual(
            st_orig["bind_fail"], "ap_profiles.xml:orig_mount,start_wifi.sh:orig_mount"
        )

        # 2) Second bind-mount failure (dst_mount) with clean umount rollback.
        self._reset_wireless_run()
        (self.feature / "aa-wireless.on").write_text("1\n")
        (self.feature / "wl128x-fw-4-sr.bin").symlink_to(comp_fw)
        orig_alias = self.orig_dir / "wl128x-fw-4-sr.bin"
        self.mount_stub.write_text(
            f'#!/bin/sh\ncase "$*" in *{shlex.quote(str(orig_alias))}) exit 0;; esac\nexit 1\n'
        )
        self.mount_stub.chmod(0o700)
        r_dst = self.run_helper()
        self.assertEqual(r_dst.returncode, 0, r_dst.stderr)
        self.assert_released(0)
        st_dst = self.read_devmgr_status()
        self.assertEqual(st_dst["status"], "degraded")
        self.assertEqual(st_dst["reason"], "bind_fail")
        self.assertEqual(st_dst["bind_ok"], "none")
        self.assertEqual(st_dst["bind_fail"], "wl128x-fw-4-sr.bin:dst_mount")

        # 3) Second bind-mount AND umount rollback failure (dst_mount_rollback).
        self._reset_wireless_run()
        (self.feature / "aa-wireless.on").write_text("1\n")
        (self.feature / "wl128x-fw-4-sr.bin").symlink_to(comp_fw)
        self.umount_stub.write_text("#!/bin/sh\nexit 1\n")
        self.umount_stub.chmod(0o700)
        r_rb = self.run_helper()
        self.assertEqual(r_rb.returncode, 0, r_rb.stderr)
        self.assert_released(0)
        st_rb = self.read_devmgr_status()
        self.assertEqual(st_rb["status"], "degraded")
        self.assertEqual(st_rb["reason"], "bind_fail")
        self.assertEqual(st_rb["bind_fail"], "wl128x-fw-4-sr.bin:dst_mount_rollback")

        # 4) Partial bind success + validation refusal (wrong composed mode on start_wifi.sh).
        self._reset_wireless_run()
        self.mount_stub.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$*" >> {shlex.quote(str(self.mount_log))}\n'
        )
        self.mount_stub.chmod(0o700)
        (self.feature / "wireless.on").write_text("1\n")
        (self.feature / "ap_profiles.xml").symlink_to(comp_ap)
        (self.feature / "start_wifi.sh").symlink_to(comp_sw)
        comp_sw.chmod(0o600)
        try:
            r_part = self.run_helper()
            self.assertEqual(r_part.returncode, 0, r_part.stderr)
            self.assert_released(1)
            st_part = self.read_devmgr_status()
            self.assertEqual(st_part["status"], "degraded")
            self.assertEqual(st_part["reason"], "bind_fail")
            self.assertEqual(st_part["bind_ok"], "ap_profiles.xml")
            self.assertEqual(st_part["bind_fail"], "start_wifi.sh:src_mode")
        finally:
            comp_sw.chmod(0o700)

    def test_devmgr_status_early_preflight_failures_and_guards(self):
        status_path = self.root / "devmgr-status"
        status_tmp = self.root / "devmgr-status.tmp"
        saved_script = self.script.read_text()
        valid_boot = self.boot.readlink().as_posix()

        def reset_preflight() -> None:
            self.root.chmod(0o700)
            self.script.write_text(saved_script)
            if self.feature.is_symlink():
                self.feature.unlink()
            if not self.feature.exists():
                self.feature.mkdir(mode=0o700)
            self.feature.chmod(0o700)
            if self.boot.exists() or self.boot.is_symlink():
                self.boot.unlink()
            self.boot.symlink_to(valid_boot)
            bfile = self.feature / "boot-id"
            if bfile.is_dir() and not bfile.is_symlink():
                shutil.rmtree(bfile)
            elif bfile.exists() or bfile.is_symlink():
                bfile.unlink()
            bfile.write_text(valid_boot + "\n")
            (self.feature / "wireless-ready").unlink(missing_ok=True)
            for p in (status_path, status_tmp):
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                elif p.exists() or p.is_symlink():
                    p.unlink()

        def assert_preflight_status(expected_reason: str) -> None:
            st = self.read_devmgr_status()
            self.assertEqual(st["status"], "fail_open")
            self.assertEqual(st["reason"], expected_reason)
            self.assertEqual(st["applied"], "0")
            self.assertEqual(st["step"], "preflight")
            self.assertEqual(st["devmgr"], "skipped")
            self.assertEqual(st["aa_prep"], "0")
            self.assertEqual(st["tune"], "0")
            self.assertEqual(st["bind_ok"], "none")
            self.assertEqual(st["bind_fail"], "none")

        try:
            # 1) Valid root dir: each preflight step emits structured fail_open status and exits non-zero.
            reset_preflight()
            self.feature.chmod(0o755)
            r = self.run_helper()
            self.assertNotEqual(r.returncode, 0)
            self.assertFalse((self.feature / "wireless-ready").exists())
            assert_preflight_status("preflight_feature_dir")

            reset_preflight()
            self.boot.unlink()
            r = self.run_helper()
            self.assertNotEqual(r.returncode, 0)
            assert_preflight_status("preflight_boot_id_link")

            reset_preflight()
            self.script.write_text(
                saved_script.replace("live_boot=", "readlink() { return 1; }\nlive_boot=", 1)
            )
            r = self.run_helper()
            self.assertNotEqual(r.returncode, 0)
            assert_preflight_status("preflight_boot_id_read")

            reset_preflight()
            (self.feature / "boot-id").write_text("short\n")
            r = self.run_helper()
            self.assertNotEqual(r.returncode, 0)
            assert_preflight_status("preflight_saved_boot_file")

            reset_preflight()
            self.script.write_text(
                saved_script.replace("live_boot=", "cat() { return 1; }\nlive_boot=", 1)
            )
            r = self.run_helper()
            self.assertNotEqual(r.returncode, 0)
            assert_preflight_status("preflight_saved_boot_read")

            reset_preflight()
            (self.feature / "boot-id").write_text("00000000-0000-0000-0000-000000000099\n")
            r = self.run_helper()
            self.assertNotEqual(r.returncode, 0)
            assert_preflight_status("preflight_boot_id_match")

            reset_preflight()
            (self.feature / "wireless-ready").write_text("")
            r = self.run_helper()
            self.assertNotEqual(r.returncode, 0)
            assert_preflight_status("preflight_wireless_ready")

            # 2) Symlinked devmgr-status is never followed during preflight failure.
            reset_preflight()
            canary = self.root / "preflight-canary"
            canary.write_text("KEEP\n")
            status_path.symlink_to(canary)
            self.boot.unlink()
            r = self.run_helper()
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue(status_path.is_symlink())
            self.assertEqual(canary.read_text(), "KEEP\n")
            self.assertFalse(status_tmp.exists() or status_tmp.is_symlink())

            # 3) --prepare sub-invocation failing preflight must NOT clobber devmgr-status.
            reset_preflight()
            status_path.write_text("status=ok reason=prior\n")
            status_path.chmod(0o600)
            self.boot.unlink()
            ack = self.root / "prep-ack"
            go = self.root / "prep-go"
            go.write_text("go\n")
            prep_cmd = (
                f'exec {shlex.join([*self.shell, str(self.script)])} --prepare "$$" '
                f"3>{shlex.quote(str(ack))} 4<{shlex.quote(str(go))}"
            )
            r_prep = subprocess.run(
                [*self.shell, "-c", prep_cmd], capture_output=True, text=True, timeout=5
            )
            self.assertNotEqual(r_prep.returncode, 0)
            self.assertEqual(status_path.read_text(), "status=ok reason=prior\n")

            # 4) Invalid root dir mode / symlink / non-root must NOT write devmgr-status.
            reset_preflight()
            self.root.chmod(0o755)
            r_mode = self.run_helper()
            self.assertNotEqual(r_mode.returncode, 0)
            self.assertFalse(status_path.exists() or status_path.is_symlink())

            reset_preflight()
            self.script.write_text(
                saved_script.replace(f'test "$(id -u)" = {os.getuid()}', 'test "$(id -u)" = 999999')
            )
            r_uid = self.run_helper()
            self.assertNotEqual(r_uid.returncode, 0)
            self.assertFalse(status_path.exists() or status_path.is_symlink())

            reset_preflight()
            sym_parent = tempfile.TemporaryDirectory()
            self.addCleanup(sym_parent.cleanup)
            sym_root = Path(sym_parent.name).resolve() / "sym-ram"
            sym_root.symlink_to(self.root)
            self.script.write_text(saved_script.replace(str(self.root), str(sym_root)))
            r_sym = self.run_helper()
            self.assertNotEqual(r_sym.returncode, 0)
            self.assertFalse(status_path.exists() or status_path.is_symlink())
        finally:
            reset_preflight()

    def test_tune_wireless_irq_affinity_guards(self):
        irq_cases = (
            ("irq55", self.irq55_mmc0, self.irq55_aff),
            ("irq38", self.irq38_ipu, self.irq38_aff),
            ("irq44", self.irq44_vpu, self.irq44_aff),
        )
        for label, handler_dir, aff_file in irq_cases:
            with self.subTest(irq=label):

                def reset_irq_run():
                    self._reset_wireless_run()
                    (self.feature / "wireless.on").write_text("1\n")
                    for _, d, f in irq_cases:
                        if d.is_symlink():
                            d.unlink()
                        if not d.exists():
                            d.mkdir(mode=0o700)
                        if f.is_symlink() or f.exists():
                            f.unlink()
                        f.write_text("1\n")
                    if handler_dir.is_symlink():
                        handler_dir.unlink()
                    elif handler_dir.exists():
                        shutil.rmtree(handler_dir)
                    if aff_file.is_symlink() or aff_file.exists():
                        aff_file.unlink()

                # 1) Missing handler directory leaves smp_affinity untouched.
                reset_irq_run()
                aff_file.write_text("1\n")
                r_nommc = self.run_helper()
                self.assertEqual(r_nommc.returncode, 0, r_nommc.stderr)
                self.assert_released(1)
                self.assertEqual(aff_file.read_text(), "1\n")

                # 2) Symlinked handler directory leaves smp_affinity untouched.
                reset_irq_run()
                decoy_dir = self.root / f"decoy-{label}-dir"
                decoy_dir.mkdir(mode=0o700, exist_ok=True)
                handler_dir.symlink_to(decoy_dir)
                aff_file.write_text("1\n")
                r_symdir = self.run_helper()
                self.assertEqual(r_symdir.returncode, 0, r_symdir.stderr)
                self.assert_released(1)
                self.assertEqual(aff_file.read_text(), "1\n")

                # 3) Symlinked smp_affinity leaves target file untouched.
                reset_irq_run()
                handler_dir.mkdir(mode=0o700)
                decoy_file = self.root / f"decoy-{label}-aff"
                decoy_file.write_text("1\n")
                aff_file.symlink_to(decoy_file)
                r_symfile = self.run_helper()
                self.assertEqual(r_symfile.returncode, 0, r_symfile.stderr)
                self.assert_released(1)
                self.assertEqual(decoy_file.read_text(), "1\n")

                # 4) Valid handler dir + regular smp_affinity writes "2\n".
                reset_irq_run()
                handler_dir.mkdir(mode=0o700)
                aff_file.write_text("1\n")
                r_ok = self.run_helper()
                self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
                self.assert_released(1)
                self.assertEqual(aff_file.read_text(), "2\n")

    def test_composed_start_wifi_elp_timeout_tail_behavior(self):
        """Execute the exact kTail from oc-compose.c under /bin/sh across all debugfs/poll scenarios."""
        compose_src = (ROOT / "cmu/installer/core/oc-compose.c").read_text()
        marker = "static const char kTail[]=\n"
        start = compose_src.index(marker) + len(marker)
        end = compose_src.index(";\n            ok=oc_write_all", start)
        raw_lines = []
        for line in compose_src[start:end].splitlines():
            s = line.strip()
            self.assertTrue(s.startswith('"') and s.endswith('"'), s)
            # Unescape C string literal escapes used in kTail (\\n, \\", \\\\).
            body = s[1:-1]
            out = []
            i = 0
            while i < len(body):
                if body[i] == "\\" and i + 1 < len(body):
                    nxt = body[i + 1]
                    if nxt == "n":
                        out.append("\n")
                    elif nxt == '"':
                        out.append('"')
                    elif nxt == "\\":
                        out.append("\\")
                    else:
                        out.append(body[i : i + 2])
                    i += 2
                else:
                    out.append(body[i])
                    i += 1
            raw_lines.append("".join(out))
        tail_script = "#!/bin/sh\n" + "".join(raw_lines)

        # Syntax check exact unmodified tail with self.shell -n.
        raw_path = self.root / "start_wifi_tail_raw.sh"
        raw_path.write_text(tail_script)
        syn = subprocess.run([*self.shell, "-n", str(raw_path)], capture_output=True, text=True)
        self.assertEqual(syn.returncode, 0, syn.stderr)

        dbg_dir = self.root / "debug"
        mounts_file = self.root / "proc_mounts"
        ready_file = self.root / "start_wifi_ready"
        bb_stub = self.root / "busybox_stub.sh"
        bb_log = self.root / "busybox.log"
        usleep_cnt = self.root / "usleep.cnt"

        rewritten = (
            tail_script.replace("/bin/busybox", str(bb_stub))
            .replace("/proc/self/mounts", str(mounts_file))
            .replace("/sys/kernel/debug", str(dbg_dir))
            .replace("/var/run/start_wifi_ready", str(ready_file))
        )
        run_path = self.root / "start_wifi_tail_run.sh"
        run_path.write_text(rewritten)
        run_path.chmod(0o700)

        def write_bb_stub(
            *,
            mount_rc: int = 0,
            umount_rc: int = 0,
            umount_lazy_rc: int = 0,
            create_on_mount: str = "",
            create_on_usleep: tuple[int, str] | None = None,
        ) -> None:
            on_mount = ""
            if create_on_mount:
                target = dbg_dir / create_on_mount
                on_mount = (
                    f"mkdir -p {shlex.quote(str(target.parent))} && "
                    f": > {shlex.quote(str(target))}\n"
                )
            on_usleep = ""
            if create_on_usleep is not None:
                after_n, rel = create_on_usleep
                target = dbg_dir / rel
                on_usleep = (
                    f"c=0; test -f {shlex.quote(str(usleep_cnt))} && c=$(cat {shlex.quote(str(usleep_cnt))})\n"
                    f'c=$((c + 1)); printf "%s\\n" "$c" > {shlex.quote(str(usleep_cnt))}\n'
                    f'if test "$c" -eq {after_n}; then '
                    f"mkdir -p {shlex.quote(str(target.parent))} && : > {shlex.quote(str(target))}; fi\n"
                )
            grep_bin = shutil.which("grep") or "/usr/bin/grep"
            bb_stub.write_text(
                "#!/bin/sh\n"
                'cmd="$1"; shift\n'
                f'printf "%s %s\\n" "$cmd" "$*" >> {shlex.quote(str(bb_log))}\n'
                'case "$cmd" in\n'
                f'  grep) exec {shlex.quote(grep_bin)} "$@" ;;\n'
                "  mount)\n"
                f"    if test {mount_rc} -ne 0; then exit {mount_rc}; fi\n"
                f"    {on_mount}"
                "    exit 0 ;;\n"
                "  umount)\n"
                '    case " $* " in\n'
                f'      *" -l "*) exit {umount_lazy_rc} ;;\n'
                f"      *) exit {umount_rc} ;;\n"
                "    esac ;;\n"
                "  usleep)\n"
                f"    {on_usleep}"
                "    exit 0 ;;\n"
                "  *) exit 1 ;;\n"
                "esac\n"
            )
            bb_stub.chmod(0o700)

        def reset_case() -> None:
            if dbg_dir.is_symlink() or dbg_dir.is_file():
                dbg_dir.unlink()
            elif dbg_dir.is_dir():
                shutil.rmtree(dbg_dir)
            dbg_dir.mkdir(mode=0o700)
            for p in (ready_file, bb_log, usleep_cnt):
                p.unlink(missing_ok=True)
            mounts_file.write_text("/dev/ffx01p1 / relfs ro,noatime 0 0\n")

        # (a) Unmounted debugfs -> mounts with -i -n, writes 1000\n to phy0, unmounts with -n, zero stderr.
        reset_case()
        write_bb_stub(create_on_mount="ieee80211/phy0/wl12xx/elp_timeout")
        r = subprocess.run([*self.shell, str(run_path)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertTrue(ready_file.exists())
        self.assertEqual((dbg_dir / "ieee80211/phy0/wl12xx/elp_timeout").read_text(), "1000\n")
        log_lines = bb_log.read_text().splitlines()
        self.assertIn(f"mount -i -n -t debugfs none {dbg_dir}", log_lines)
        self.assertIn(f"umount -n {dbg_dir}", log_lines)
        self.assertFalse(any(line.startswith("usleep ") for line in log_lines))

        # (b) Already-mounted debugfs -> writes to phy1 without mounting or unmounting.
        reset_case()
        mounts_file.write_text(f"none {dbg_dir} debugfs rw,relatime 0 0\n")
        elp1 = dbg_dir / "ieee80211/phy1/wl12xx/elp_timeout"
        elp1.parent.mkdir(parents=True)
        elp1.write_text("20\n")
        write_bb_stub()
        r = subprocess.run([*self.shell, str(run_path)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertTrue(ready_file.exists())
        self.assertEqual(elp1.read_text(), "1000\n")
        log_lines = bb_log.read_text().splitlines()
        self.assertFalse(any(line.startswith("mount ") for line in log_lines))
        self.assertFalse(any(line.startswith("umount ") for line in log_lines))

        # (c) Delayed elp_timeout creation + primary umount EBUSY -> poll succeeds & falls back to umount -n -l.
        reset_case()
        write_bb_stub(
            umount_rc=1,
            umount_lazy_rc=0,
            create_on_usleep=(3, "ieee80211/phy0/wl12xx/elp_timeout"),
        )
        r = subprocess.run([*self.shell, str(run_path)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertTrue(ready_file.exists())
        self.assertEqual((dbg_dir / "ieee80211/phy0/wl12xx/elp_timeout").read_text(), "1000\n")
        log_lines = bb_log.read_text().splitlines()
        self.assertEqual(sum(1 for line in log_lines if line == "usleep 50000"), 3)
        self.assertIn(f"umount -n {dbg_dir}", log_lines)
        self.assertIn(f"umount -n -l {dbg_dir}", log_lines)

        # (d) Mount failure AND missing elp_timeout -> zero stderr noise, fails open, touches start_wifi_ready.
        reset_case()
        write_bb_stub(mount_rc=1)
        r = subprocess.run([*self.shell, str(run_path)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertTrue(ready_file.exists())
        log_lines = bb_log.read_text().splitlines()
        self.assertFalse(any(line.startswith("umount ") for line in log_lines))

        reset_case()
        write_bb_stub(
            mount_rc=0
        )  # never creates elp_timeout -> bounded 20-try poll then clean umount
        r = subprocess.run([*self.shell, str(run_path)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertTrue(ready_file.exists())
        log_lines = bb_log.read_text().splitlines()
        self.assertEqual(sum(1 for line in log_lines if line == "usleep 50000"), 20)
        self.assertIn(f"umount -n {dbg_dir}", log_lines)
