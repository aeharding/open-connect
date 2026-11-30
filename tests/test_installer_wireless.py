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
    b"<config><name>bWifiSupport</name><value>FALSE</value></config>\n"
    b"<config><name>location</name><value>actual-gps-provider</value></config>\n"
    b"<config><name>bOOBSupport</name><value>FALSE</value></config>\n</root>\n"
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
        source = source.replace("600:0:0", f"600:{os.getuid()}:{os.getgid()}")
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

    def test_changes_only_two_flags_and_preserves_metadata_and_physical_inputs(self):
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        expected = XML
        for name in (b"bWifiSupport", b"bOOBSupport"):
            old = b"<name>" + name + b"</name><value>FALSE</value>"
            expected = expected.replace(old, old.replace(b"FALSE", b"TRUE"))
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
        idx = next(i for i, line in enumerate(lines) if 'test "$acknowledged" = "$worker"' in line)
        lines[idx + 1] = 'process_stat="$worker (worker) S $$"\n'
        self.script.write_text("".join(lines))
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), XML)
        self.assert_released(0)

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

    def test_positive_pid_termination_after_session_before_ack_does_not_authorize_preparation(self):
        self.assertEqual(self.interrupt_at(self.pause_launcher(True), 0), XML)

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
        self.assertEqual(content, XML.replace(b">FALSE<", b">TRUE<"))

    def test_early_failure_before_worker_launch_releases_device_manager_without_unbound_var(self):
        # Pre-existing wireless-ack triggers EXIT trap before background worker launches ($! unset).
        (self.feature / "wireless-ack").write_text("stale\n")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assert_released(0)
        self.assertEqual(self.target.read_bytes(), XML)

    def test_wireless_latency_tuning_applies_only_on_exact_stock_hashes(self):
        block = (
            "<wpa_pairwise>2</wpa_pairwise>\n"
            "<dtim_period>1</dtim_period>\n"
            "<logger_syslog_level>2</logger_syslog_level>\n"
            "<logger_stdout_level>2</logger_stdout_level>\n"
            "<beacon_int>100</beacon_int>\n"
            "<ht_capab>[SMPS-STATIC][GF][SHORT-GI-20][RX-STBC1]</ht_capab>\n"
        )
        ap_xml = (
            "<AP_PROFILES>\n"
            f"<AP_SETTINGS_OPEN>\n{block}</AP_SETTINGS_OPEN>\n"
            f"<AP_SETTINGS_WEP>\n{block}</AP_SETTINGS_WEP>\n"
            f"<AP_SETTINGS_WPA>\n{block}</AP_SETTINGS_WPA>\n"
            "</AP_PROFILES>\n"
        )
        tuned_block = (
            "<wpa_pairwise>4</wpa_pairwise>\n"
            "<dtim_period>1</dtim_period>\n"
            "<logger_syslog_level>4</logger_syslog_level>\n"
            "<logger_stdout_level>4</logger_stdout_level>\n"
            "<beacon_int>40</beacon_int>\n"
            "<ht_capab>[SHORT-GI-20][RX-STBC1]</ht_capab>\n"
        )
        expected_ap = (
            "<AP_PROFILES>\n"
            f"<AP_SETTINGS_OPEN>\n{tuned_block}</AP_SETTINGS_OPEN>\n"
            f"<AP_SETTINGS_WEP>\n{tuned_block}</AP_SETTINGS_WEP>\n"
            f"<AP_SETTINGS_WPA>\n{tuned_block}</AP_SETTINGS_WPA>\n"
            "</AP_PROFILES>\n"
        )
        start_wifi = (
            "#!/bin/sh\n"
            "TESTMODEFILE=/tmp/testmode\n"
            "if [[ -f $TESTMODEFILE ]] ; then\n"
            "  echo test\n"
            "fi\n"
            "insmod /lib/modules/3.0.35/kernel/drivers/net/wireless/wl12xx/wl12xx.ko\n"
            "ifconfig wlan0 up\n"
            "touch /var/run/start_wifi_ready\n"
        )
        expected_sw = (
            "#!/bin/sh\n"
            "TESTMODEFILE=/tmp/testmode\n"
            "if [[ -f $TESTMODEFILE ]] ; then\n"
            "  echo test\n"
            "fi\n"
            "insmod /lib/modules/3.0.35/kernel/drivers/net/wireless/wl12xx/wl12xx.ko ap_ch_is_dominant=1\n"
            "ifconfig wlan0 up\n"
            "insmod /lib/modules/3.0.35/kernel/net/ipv4/netfilter/iptable_mangle.ko 2>/dev/null || :\n"
            "insmod /lib/modules/3.0.35/kernel/net/netfilter/xt_DSCP.ko 2>/dev/null || :\n"
            "/usr/sbin/iptables -t mangle -A POSTROUTING -o wlan0 -j DSCP --set-dscp-class EF 2>/dev/null || :\n"
            "touch /var/run/start_wifi_ready\n"
        )
        self.ap_path.write_text(ap_xml)
        self.sw_path.write_text(start_wifi)

        src = self.script.read_text()
        for old_h, new_text in (
            ("300183f1fc50f7254b3fc3ac5b86f25b974f68ca255fa0317141b850ad71d534", ap_xml),
            ("6969735cf0c102fb133a8dcdeca9142093add808a4fe40180b88ff394538bb8b", expected_ap),
            ("6fd8a5da8eb8fee021c07a18400afcfc907d5141a01993fe9490ec6d6d5f9cce", start_wifi),
            ("b5d538446b6baa8bd7330ebfe3f7dd98a4bc15e5f75e3350baffffef6f6d4df9", expected_sw),
        ):
            self.assertIn(old_h, src)
            src = src.replace(old_h, hashlib.sha256(new_text.encode()).hexdigest())
        self.script.write_text(src)

        def reset_run():
            self.target.write_bytes(XML)
            for name in (
                "wireless-ready",
                "wireless-original.xml",
                "wireless-ack",
                "wireless-go",
                "ap_profiles.xml",
                "ap_profiles.xml.tmp",
                "start_wifi.sh",
                "start_wifi.sh.tmp",
            ):
                (self.feature / name).unlink(missing_ok=True)
            for p in (self.mount_log, self.tcp_ll, self.tcp_rm):
                p.unlink(missing_ok=True)

        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assert_released(1)
        self.assertEqual(self.tcp_ll.read_text(), "1\n")
        self.assertEqual(self.tcp_rm.read_text(), "4096 262144 1048576\n")
        staged_ap = self.feature / "ap_profiles.xml"
        staged_sw = self.feature / "start_wifi.sh"
        self.assertEqual(staged_ap.read_text(), expected_ap)
        self.assertEqual(staged_ap.stat().st_mode & 0o777, 0o644)
        self.assertEqual(staged_sw.read_text(), expected_sw)
        self.assertEqual(staged_sw.stat().st_mode & 0o777, 0o755)
        self.assertIn(f"-n -o bind {staged_ap} {self.ap_path}", self.mount_log.read_text())
        self.assertIn(f"-n -o bind {staged_sw} {self.sw_path}", self.mount_log.read_text())

        # Mismatched stock hashes must fail closed and skip bind-mounts cleanly.
        reset_run()
        self.ap_path.write_text(ap_xml + "<!-- foreign -->\n")
        self.sw_path.write_text(start_wifi + "# foreign\n")
        r_mismatch = self.run_helper()
        self.assertEqual(r_mismatch.returncode, 0, r_mismatch.stderr)
        self.assert_released(1)
        self.assertFalse(staged_ap.exists())
        self.assertFalse(staged_sw.exists())
        self.assertFalse(self.mount_log.exists())

        # Symlink inputs are refused.
        reset_run()
        real_ap = self.root / "real_ap.xml"
        real_sw = self.root / "real_sw.sh"
        real_ap.write_text(ap_xml)
        real_sw.write_text(start_wifi)
        self.ap_path.unlink()
        self.sw_path.unlink()
        self.ap_path.symlink_to(real_ap)
        self.sw_path.symlink_to(real_sw)
        r_sym = self.run_helper()
        self.assertEqual(r_sym.returncode, 0, r_sym.stderr)
        self.assert_released(1)
        self.assertFalse(staged_ap.exists())
        self.assertFalse(staged_sw.exists())
        self.assertFalse(self.mount_log.exists())

        # Restore real files: pre-existing staged targets must be preserved untouched.
        reset_run()
        self.ap_path.unlink()
        self.sw_path.unlink()
        self.ap_path.write_text(ap_xml)
        self.sw_path.write_text(start_wifi)
        staged_ap.write_text("foreign-ap\n")
        staged_sw.write_text("foreign-sw\n")
        r_exist = self.run_helper()
        self.assertEqual(r_exist.returncode, 0, r_exist.stderr)
        self.assert_released(1)
        self.assertEqual(staged_ap.read_text(), "foreign-ap\n")
        self.assertEqual(staged_sw.read_text(), "foreign-sw\n")
        self.assertFalse(self.mount_log.exists())

        # Post-transform hash mismatch must clean up .tmp and skip bind-mounts.
        reset_run()
        saved_script = self.script.read_text()
        self.script.write_text(
            saved_script.replace(
                hashlib.sha256(expected_ap.encode()).hexdigest(), "0" * 64
            ).replace(hashlib.sha256(expected_sw.encode()).hexdigest(), "0" * 64)
        )
        r_badout = self.run_helper()
        self.assertEqual(r_badout.returncode, 0, r_badout.stderr)
        self.assert_released(1)
        self.assertFalse(staged_ap.exists())
        self.assertFalse((self.feature / "ap_profiles.xml.tmp").exists())
        self.assertFalse(staged_sw.exists())
        self.assertFalse((self.feature / "start_wifi.sh.tmp").exists())
        self.assertFalse(self.mount_log.exists())
        self.script.write_text(saved_script)

        # Failed mount must roll back staged files while still releasing wireless-ready=1.
        reset_run()
        self.mount_stub.write_text("#!/bin/sh\nexit 1\n")
        self.mount_stub.chmod(0o700)
        r_mntfail = self.run_helper()
        self.assertEqual(r_mntfail.returncode, 0, r_mntfail.stderr)
        self.assert_released(1)
        self.assertFalse(staged_ap.exists())
        self.assertFalse(staged_sw.exists())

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
        self.assertFalse(self.tcp_ll.exists())
        self.assertFalse(self.tcp_rm.exists())
        self.assertFalse(staged_ap.exists())
        self.assertFalse(staged_sw.exists())
        self.assertFalse(self.mount_log.exists())

    def test_prepare_aa_wireless_independent_and_coexisting_modes(self):
        bds_xml = (
            "<bds>\n"
            '  <btRadio enableRoleSwitch="false" MasterRole="false"/>\n'
            "  <serviceConfiguration>\n"
            '    <serialPort id="14" name="Existing"/>\n'
            "  </serviceConfiguration>\n"
            "</bds>\n"
        )
        expected_bds = (
            "<bds>\n"
            '  <btRadio enableRoleSwitch="true" MasterRole="false"/>\n'
            "  <serviceConfiguration>\n"
            '    <serialPort id="14" name="Existing"/>\n'
            '       <serialPort id="15" name="Android Auto Wireless" noOfInstances="1"'
            ' critical="false" enabled="true" uuidServer="4DE17A0052CB11E6BDF40800200C9A66"'
            ' uuidClient="4DE17A0052CB11E6BDF40800200C9A66" writeDelay="3"/>\n'
            "  </serviceConfiguration>\n"
            "</bds>\n"
        )
        jci_fw = (
            "#!/bin/sh\n"
            'if [ "WCP" == "$1" ]; then\n'
            "    $IPTABLES -N wcp_packets\n"
            "else\n"
            '    echo "No chain for WCP packets"\n'
            "fi\n"
            "$IPTABLES -A INPUT -p tcp -i wlan0 --dport 53 -m state --state NEW -j ACCEPT\n"
        )
        expected_fw = (
            "#!/bin/sh\n"
            'if [ "WCP" == "$1" ]; then\n'
            "    $IPTABLES -N wcp_packets\n"
            "else\n"
            '    echo "No chain for WCP packets"\n'
            "        $IPTABLES -N wcp_packets\n"
            "fi\n"
            "$IPTABLES -A INPUT -p tcp -i wlan0 --dport 53 -m state --state NEW -j ACCEPT\n"
            "    $IPTABLES -A INPUT -p tcp -i wlan0 -s 192.168.100.0/24 --dport 5277"
            " -m state --state NEW -j ACCEPT\n"
        )
        self.bds_path.write_text(bds_xml)
        self.fw_path.write_text(jci_fw)

        src = self.script.read_text()
        src = (
            src.replace(
                "33a2450c5c932f2ae3523f21e148effcce7db8341f163f7cb72ac277d96e301d",
                hashlib.sha256(bds_xml.encode()).hexdigest(),
            )
            .replace(
                "17c19ab8b818a1c504550ee14892c9f38092e0afb6b380bb7ddff035bb1cca04",
                hashlib.sha256(expected_bds.encode()).hexdigest(),
            )
            .replace(
                "c1f41c3662d88f8bc2619b1799f6a5c50e0d2ba95d6ce2411067da0898ffdaa0",
                hashlib.sha256(jci_fw.encode()).hexdigest(),
            )
            .replace(
                "b2c097a37a9fcab775bba6cac33bba8081c3f64bf43e3a0e27f7da0d2ed1e448",
                hashlib.sha256(expected_fw.encode()).hexdigest(),
            )
        )
        self.script.write_text(src)

        # 1) Independent Wireless AA (aa-wireless.on only, no wireless.on):
        #    leaves devmgr_config_edit.xml untouched, sets wireless-applied=0,
        #    and bind-mounts BdsConfiguration.xml + jci-fw.sh.
        (self.feature / "aa-wireless.on").write_text("1\n")
        res = self.run_helper()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_released(0)
        self.assertEqual(self.target.read_bytes(), XML)
        staged_bds = self.feature / "BdsConfiguration.xml"
        staged_fw = self.feature / "jci-fw.sh"
        self.assertEqual(staged_bds.read_text(), expected_bds)
        self.assertEqual(staged_fw.read_text(), expected_fw)
        mounts = self.mount_log.read_text().splitlines()
        self.assertIn(f"-n -o bind {staged_bds} {self.bds_path}", mounts)
        self.assertIn(f"-n -o bind {staged_fw} {self.fw_path}", mounts)

        # 2) Coexistence mode (wireless.on + aa-wireless.on):
        #    rewrites devmgr_config_edit.xml AND bind-mounts BdsConfiguration.xml + jci-fw.sh.
        for name in (
            "wireless-ready",
            "wireless-ack",
            "wireless-go",
            "wireless-original.xml",
            "BdsConfiguration.xml",
            "jci-fw.sh",
        ):
            p = self.feature / name
            if p.exists() or p.is_symlink():
                p.unlink()
        self.mount_log.unlink()
        (self.feature / "wireless-applied").write_text("0\n")
        (self.feature / "wireless.on").write_text("1\n")
        res2 = self.run_helper()
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assert_released(1)
        self.assertIn(
            b"<config><name>bWifiSupport</name><value>TRUE</value></config>",
            self.target.read_bytes(),
        )
        self.assertTrue(staged_bds.is_file())
        self.assertTrue(staged_fw.is_file())

        def reset_aa_only():
            for name in (
                "wireless-ready",
                "wireless-ack",
                "wireless-go",
                "wireless-original.xml",
                "wireless.on",
                "BdsConfiguration.xml",
                "BdsConfiguration.xml.tmp",
                "jci-fw.sh",
                "jci-fw.sh.tmp",
            ):
                p = self.feature / name
                if p.exists() or p.is_symlink():
                    p.unlink()
            if self.mount_log.exists():
                self.mount_log.unlink()
            (self.feature / "wireless-applied").write_text("0\n")
            (self.feature / "aa-wireless.on").write_text("1\n")

        # 3) Stock SHA-256 mismatch skips bind-mounts cleanly.
        reset_aa_only()
        self.bds_path.write_text(bds_xml + "<!-- drifted -->\n")
        self.fw_path.write_text(jci_fw + "# drifted\n")
        r_drift = self.run_helper()
        self.assertEqual(r_drift.returncode, 0, r_drift.stderr)
        self.assert_released(0)
        self.assertFalse(staged_bds.exists())
        self.assertFalse(staged_fw.exists())
        self.assertFalse(self.mount_log.exists())

        # 4) Symlink inputs are refused cleanly.
        reset_aa_only()
        bds_real = self.root / "bds_real.xml"
        fw_real = self.root / "fw_real.sh"
        bds_real.write_text(bds_xml)
        fw_real.write_text(jci_fw)
        self.bds_path.unlink()
        self.fw_path.unlink()
        self.bds_path.symlink_to(bds_real)
        self.fw_path.symlink_to(fw_real)
        r_sym = self.run_helper()
        self.assertEqual(r_sym.returncode, 0, r_sym.stderr)
        self.assert_released(0)
        self.assertFalse(staged_bds.exists())
        self.assertFalse(staged_fw.exists())
        self.assertFalse(self.mount_log.exists())

        # 5) Pre-existing staged targets are preserved untouched.
        reset_aa_only()
        self.bds_path.unlink()
        self.fw_path.unlink()
        self.bds_path.write_text(bds_xml)
        self.fw_path.write_text(jci_fw)
        staged_bds.write_text("foreign-bds\n")
        staged_fw.write_text("foreign-fw\n")
        r_pre = self.run_helper()
        self.assertEqual(r_pre.returncode, 0, r_pre.stderr)
        self.assert_released(0)
        self.assertEqual(staged_bds.read_text(), "foreign-bds\n")
        self.assertEqual(staged_fw.read_text(), "foreign-fw\n")
        self.assertFalse(self.mount_log.exists())

        # 6) Post-transform hash mismatch cleans up .tmp and skips bind-mount.
        reset_aa_only()
        saved_src = self.script.read_text()
        self.script.write_text(
            saved_src.replace(hashlib.sha256(expected_bds.encode()).hexdigest(), "0" * 64).replace(
                hashlib.sha256(expected_fw.encode()).hexdigest(), "0" * 64
            )
        )
        r_bad = self.run_helper()
        self.assertEqual(r_bad.returncode, 0, r_bad.stderr)
        self.assert_released(0)
        self.assertFalse(staged_bds.exists())
        self.assertFalse((self.feature / "BdsConfiguration.xml.tmp").exists())
        self.assertFalse(staged_fw.exists())
        self.assertFalse((self.feature / "jci-fw.sh.tmp").exists())
        self.assertFalse(self.mount_log.exists())
        self.script.write_text(saved_src)

        # 7) Mount failure rolls back staged files cleanly.
        reset_aa_only()
        self.mount_stub.write_text("#!/bin/sh\nexit 1\n")
        self.mount_stub.chmod(0o700)
        r_mfail = self.run_helper()
        self.assertEqual(r_mfail.returncode, 0, r_mfail.stderr)
        self.assert_released(0)
        self.assertFalse(staged_bds.exists())
        self.assertFalse(staged_fw.exists())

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
