"""Offline shell execution tests for cmu/installer/startup-hook.sh and startup-join.sh."""

import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "cmu/installer"


class StartupHookAndJoinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._shim_dir = tempfile.TemporaryDirectory()
        cls._shims = Path(cls._shim_dir.name).resolve()
        # Minimal BusyBox-style `timeout -t SEC CMD...` shims, created once per class
        # and warmed on macOS so syspolicyd first-exec evaluation does not stall
        # inside startup-hook.sh's 1 s `read -t 1` gate window under parallel load.
        cls._timeout_bin = cls._shims / "timeout"
        cls._timeout_bin.write_text('#!/bin/sh\nif [ "$1" = -t ]; then shift 2; fi\nexec "$@"\n')
        cls._timeout_bin.chmod(0o700)
        cls._bb_shim = cls._shims / "busybox"
        cls._bb_shim.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = timeout ]; then shift; if [ "$1" = -t ]; then shift 2; fi; fi\n'
            'exec "$@"\n'
        )
        cls._bb_shim.chmod(0o700)
        cls._sel_bin = cls._shims / "open-connect-boot-select"
        cls._sel_bin.write_text('#!/bin/sh\neval "$OC_TEST_SELECTOR_BODY"\n')
        cls._sel_bin.chmod(0o700)
        real_sleep = shutil.which("sleep") or "/bin/sleep"
        cls._sleep_shim = cls._shims / "watcher-sleep"
        cls._sleep_shim.write_text(
            "#!/bin/sh\n"
            'if [ "${1:-}" = __warmup ]; then exit 0; fi\n'
            'if [ -n "${1:-}" ]; then printf "1\\n" >> "$1"; fi\n'
            f"exec {shlex.quote(real_sleep)} 0.02\n"
        )
        cls._sleep_shim.chmod(0o700)
        cls._recover_tools = cls._shims / "recover-tools"
        cls._recover_tools.mkdir(mode=0o700)
        (cls._recover_tools / "id").write_text("#!/bin/sh\necho 0\n")
        (cls._recover_tools / "id").chmod(0o700)
        (cls._recover_tools / "stat").write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            "from pathlib import Path\n"
            "a = sys.argv[1:]\n"
            "fmt = a[0][2:] if a[0].startswith('-c') and a[0] != '-c' else a[1]\n"
            "st = Path(a[-1]).lstat()\n"
            "vals = {'a': format(st.st_mode & 0o777, 'o'), 'u': 0, 'g': 0}\n"
            "for k, v in vals.items(): fmt = fmt.replace('%' + k, str(v))\n"
            "print(fmt)\n"
        )
        (cls._recover_tools / "stat").chmod(0o700)
        if sys.platform == "darwin":
            subprocess.run(
                [str(cls._bb_shim), "timeout", "-t", "5", str(cls._sel_bin)],
                env={**os.environ, "OC_TEST_SELECTOR_BODY": "exit 0"},
                check=True,
                timeout=10,
            )
            subprocess.run([str(cls._timeout_bin), "-t", "5", "true"], check=True, timeout=10)
            subprocess.run([str(cls._sleep_shim), "__warmup"], check=True, timeout=10)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._shim_dir.cleanup()

    def _run_hook(
        self,
        selector_body: str,
        *,
        with_ignition: bool = False,
        with_startup_times: bool = False,
        recover_marker: bool = False,
        fail_mktemp: bool = False,
        real_recover: dict | None = None,
    ):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram = root / "ram"
            ram.mkdir(mode=0o700)
            tools = root / "tools"
            tools.mkdir(mode=0o700)
            uptime = root / "uptime"
            uptime.write_text("100.00 50.00\n")

            if with_ignition:
                ig_dir = ram / "ignition"
                ig_dir.mkdir(mode=0o700)
                ig_bin = ig_dir / "ignition"
                ig_bin.write_text(
                    "#!/bin/sh\n"
                    'if [ "${1:-}" = __warmup ]; then exit 0; fi\n'
                    f": > {shlex.quote(str(root / 'ignition-ran'))}\n"
                )
                ig_bin.chmod(0o700)
                if sys.platform == "darwin":
                    subprocess.run([str(ig_bin), "__warmup"], check=True, timeout=10)

            if with_startup_times:
                (ram / "startup-times").write_text("")

            mktemp_bin = None
            if fail_mktemp:
                mktemp_bin = tools / "mktemp"
                mktemp_bin.write_text("#!/bin/sh\nexit 1\n")
                mktemp_bin.chmod(0o700)

            sel_bin = self._sel_bin
            timeout_bin = self._timeout_bin
            bb_shim = self._bb_shim

            data = None
            mounts_file = None
            if real_recover is not None:
                data = root / "data"
                data.mkdir(mode=0o700)
                mounts_file = root / "mounts"
                mounts_text = real_recover.get(
                    "mounts",
                    "rootfs / rootfs rw 0 0\n"
                    "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
                    "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n",
                )
                mounts_file.write_text(
                    mounts_text.replace("@DATA@", str(data)).replace("@RAM@", str(ram))
                )
                inst_bytes = (
                    f'#!/bin/sh\nprintf \'%s|%s|%s\\n\' "$1" "$2" "$3" > '
                    f"{shlex.quote(str(root / 'recover-ran'))}\nexit 0\n"
                ).encode()
                inst_sha = hashlib.sha256(inst_bytes).hexdigest()
                if real_recover.get("tamper_install_digest"):
                    mf_text = f"{'0' * 64}  install\n"
                else:
                    mf_text = f"{inst_sha}  install\n"
                pkg_id = hashlib.sha256(mf_text.encode()).hexdigest()
                pkg_dir = data / "packages" / pkg_id
                pkg_dir.mkdir(parents=True, mode=0o700)
                (data / "packages").chmod(0o700)
                pkg_dir.chmod(0o700)
                (pkg_dir / "install").write_bytes(inst_bytes)
                (pkg_dir / "install").chmod(0o700)
                if real_recover.get("symlink_install"):
                    real_inst = root / "real-install"
                    (pkg_dir / "install").rename(real_inst)
                    (pkg_dir / "install").symlink_to(real_inst)
                (pkg_dir / "files.sha256").write_text(mf_text)
                (pkg_dir / "files.sha256").chmod(0o600)
                rec_fmt = real_recover.get("record_format", "OC1")
                (data / "record").write_text(
                    f"{rec_fmt}|active|{'a' * 32}|{pkg_id}|{'b' * 64}|{'c' * 64}|-|-|-|3|-|-|-\n"
                )
                (data / "record").chmod(0o600)
                if real_recover.get("symlink_data"):
                    real_data = root / "real-data"
                    data.rename(real_data)
                    data.symlink_to(real_data)

            hook = (ASSETS / "startup-hook.sh").read_text()
            join = (ASSETS / "startup-join.sh").read_text()
            for text_name, src in (("hook", hook), ("join", join)):
                src = src.replace("/proc/uptime", str(uptime))
                src = src.replace("/usr/bin/open-connect-boot-select", str(sel_bin))
                src = src.replace("/bin/busybox", str(bb_shim))
                # Standalone BusyBox builds run built-in timeout without searching PATH.
                src = src.replace("if timeout -t ", f"if {shlex.quote(str(timeout_bin))} -t ")
                if mktemp_bin is not None and text_name == "hook":
                    # Standalone BusyBox builds also bypass PATH for built-in mktemp.
                    src = src.replace(
                        "oc_directory=$(mktemp -d ",
                        f"oc_directory=$({shlex.quote(str(mktemp_bin))} -d ",
                    )
                if real_recover is not None:
                    src = src.replace("/proc/self/mounts", str(mounts_file))
                    src = src.replace("/tmp/mnt/data_persist/open-connect", str(data))
                src = src.replace("/tmp/open-connect", str(ram))
                src = src.replace("/tmp/.open-connect-gate-XXXXXX", str(root / "gate-XXXXXX"))
                if recover_marker and text_name == "hook":
                    # Replace the inner root-mount recovery subshell with a deterministic marker.
                    start = src.index(
                        f'if {shlex.quote(str(timeout_bin))} -t "$oc_wait" sh -c \'set -eu'
                    )
                    end = src.index("'; then", start) + len("'; then")
                    src = (
                        src[:start]
                        + f'if sh -c ": > {shlex.quote(str(root / "recover-ran"))}"; then'
                        + src[end:]
                    )
                if text_name == "hook":
                    hook = src
                else:
                    join = src

            path_entries = [str(tools), str(self._shims)]
            if real_recover is not None:
                path_entries.append(str(self._recover_tools))
            path_prefix = os.pathsep.join(path_entries)

            driver = root / "driver.sh"
            driver.write_text(
                "set -u\n"
                f'export PATH={shlex.quote(path_prefix)}:"$PATH"\n'
                "SMCFG_NORMALMODE=stock-normal\n"
                "SMCFG_WCPMODE=stock-wcp\n"
                + hook
                + "\n"
                + join
                + "\n"
                + 'printf "NORMAL=%s\\nWCP=%s\\nRES=%s\\nREL=%s\\n" '
                '"$SMCFG_NORMALMODE" "$SMCFG_WCPMODE" "$oc_result" "$oc_released"\n'
            )
            env = {
                **os.environ,
                "PATH": path_prefix + os.pathsep + os.environ["PATH"],
                "OC_TEST_SELECTOR_BODY": selector_body,
            }
            res = subprocess.run(
                [*shell, str(driver)], capture_output=True, text=True, timeout=10, env=env
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stderr, "")
            self.assertEqual(list(root.glob("gate-*")), [])
            self.assertEqual(list(ram.glob(".recover-*")), [])
            out = dict(line.split("=", 1) for line in res.stdout.strip().splitlines())
            times = (ram / "startup-times").read_text() if with_startup_times else ""
            # Brief settle for backgrounded ignition marker if expected.
            ig_ran = False
            if with_ignition:
                settle = 3.0 if out.get("RES") in ("0", "2") else 0.5
                deadline = time.monotonic() + settle
                while time.monotonic() < deadline:
                    if (root / "ignition-ran").exists():
                        ig_ran = True
                        break
                    time.sleep(0.01)
            rec_text = (root / "recover-ran").read_text() if (root / "recover-ran").exists() else ""
            return out, times, ig_ran, (root / "recover-ran").exists(), rec_text

    def test_gated_overlap_joins_sets_sm_confs_starts_ignition_and_logs_times(self):
        out, times, ig_ran, rec_ran, _ = self._run_hook(
            'printf "G"; sleep 0.05; exit 0',
            with_ignition=True,
            with_startup_times=True,
        )
        self.assertEqual(out["REL"], "true")
        self.assertEqual(out["RES"], "0")
        self.assertTrue(out["NORMAL"].endswith("/feature/sm.conf"))
        self.assertTrue(out["WCP"].endswith("/feature/sm_WCP.conf"))
        self.assertTrue(ig_ran)
        self.assertFalse(rec_ran)
        self.assertIn("oem_window_start|100.00", times)
        self.assertIn("join_entered|100.00", times)
        self.assertIn("join_returned|100.00", times)

    def test_fast_j_frame_selects_synchronously_without_overlap(self):
        out, _, ig_ran, rec_ran, _ = self._run_hook(
            'printf "J"; exit 0',
            with_ignition=True,
        )
        self.assertEqual(out["REL"], "false")
        self.assertEqual(out["RES"], "0")
        self.assertTrue(out["NORMAL"].endswith("/feature/sm.conf"))
        self.assertTrue(ig_ran)
        self.assertFalse(rec_ran)

    def test_gated_worker_failure_preserves_stock_sm_confs_and_skips_ignition(self):
        out, _, ig_ran, _, _ = self._run_hook(
            'printf "G"; sleep 0.05; exit 1',
            with_ignition=True,
        )
        self.assertEqual(out["REL"], "true")
        self.assertEqual(out["RES"], "1")
        self.assertEqual(out["NORMAL"], "stock-normal")
        self.assertEqual(out["WCP"], "stock-wcp")
        self.assertFalse(ig_ran)

    def test_oc_stock_exit_2_preserves_stock_sm_confs_and_starts_ignition(self):
        out, _, ig_ran, rec_ran, _ = self._run_hook(
            'printf "J"; exit 2',
            with_ignition=True,
        )
        self.assertEqual(out["REL"], "false")
        self.assertEqual(out["RES"], "2")
        self.assertEqual(out["NORMAL"], "stock-normal")
        self.assertEqual(out["WCP"], "stock-wcp")
        self.assertTrue(ig_ran)
        self.assertFalse(rec_ran)

    def test_delayed_frame_after_initial_read_timeout_recovers_result(self):
        for frame in ("J", "G"):
            with self.subTest(frame=frame):
                out, _, ig_ran, rec_ran, _ = self._run_hook(
                    f'sleep 1.2; printf "{frame}"; exit 0',
                    with_ignition=True,
                )
                self.assertEqual(out["REL"], "false")
                self.assertEqual(out["RES"], "0")
                self.assertTrue(out["NORMAL"].endswith("/feature/sm.conf"))
                self.assertTrue(ig_ran)
                self.assertFalse(rec_ran)

    def test_gate_setup_failure_falls_back_to_synchronous_select(self):
        out, _, ig_ran, rec_ran, _ = self._run_hook(
            'if [ "$1" = select ]; then exit 0; fi\nexit 1',
            with_ignition=True,
            fail_mktemp=True,
        )
        self.assertEqual(out["REL"], "false")
        self.assertEqual(out["RES"], "0")
        self.assertTrue(out["NORMAL"].endswith("/feature/sm.conf"))
        self.assertTrue(ig_ran)
        self.assertFalse(rec_ran)

    def test_legacy_exit_64_falls_back_to_boot_recover_and_reselects(self):
        # First invocation (select-gated) exits 64 with no frame -> oc_result=95 ->
        # boot-recover runs -> second invocation (select) exits 0!
        out, _, _, rec_ran, _ = self._run_hook(
            'if [ "$1" = select-gated ]; then exit 64; fi\nexit 0',
            recover_marker=True,
        )
        self.assertTrue(rec_ran)
        self.assertEqual(out["RES"], "0")
        self.assertTrue(out["NORMAL"].endswith("/feature/sm.conf"))

    def test_real_boot_recover_bootstrap_verifies_digest_and_runs_install(self):
        out, _, ig_ran, rec_ran, rec_text = self._run_hook(
            'if [ "$1" = select-gated ]; then printf "J"; exit 95; fi\nexit 0',
            with_ignition=True,
            real_recover={},
        )
        self.assertTrue(rec_ran)
        parts = rec_text.strip().split("|")
        self.assertEqual(len(parts), 3, rec_text)
        self.assertEqual(parts[0], "--boot-recover")
        self.assertIn("/packages/", parts[1])
        self.assertIn("/.recover-", parts[2])
        self.assertEqual(out["RES"], "0")
        self.assertTrue(out["NORMAL"].endswith("/feature/sm.conf"))
        self.assertTrue(ig_ran)

    def test_real_boot_recover_bootstrap_fails_closed_on_tampered_digest_or_bad_mount(self):
        for label, cfg in (
            ("tampered_install_digest", {"tamper_install_digest": True}),
            ("symlink_data", {"symlink_data": True}),
            ("symlink_install", {"symlink_install": True}),
            ("bad_record_format", {"record_format": "OC9"}),
            (
                "unexpected_data_mount",
                {
                    "mounts": (
                        "rootfs / rootfs rw 0 0\n"
                        "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
                        "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
                        "tmpfs @DATA@/packages tmpfs rw 0 0\n"
                    )
                },
            ),
        ):
            with self.subTest(case=label):
                out, _, ig_ran, rec_ran, _ = self._run_hook(
                    'if [ "$1" = select-gated ]; then printf "J"; exit 95; fi\nexit 0',
                    with_ignition=True,
                    real_recover=cfg,
                )
                self.assertFalse(rec_ran)
                self.assertEqual(out["RES"], "1")
                self.assertEqual(out["NORMAL"], "stock-normal")
                self.assertEqual(out["WCP"], "stock-wcp")
                self.assertFalse(ig_ran)

    def test_oc_diag_run_verifies_and_fails_closed_on_tampered_or_symlinked_inputs(self):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            tools = root / "tools"
            tools.mkdir()
            timeout_log = root / "timeout.log"
            (tools / "timeout").write_text(
                f"#!{sys.executable}\nimport os, sys\n"
                "args = sys.argv[1:]\n"
                f"with open({str(timeout_log)!r}, 'a') as f: f.write(' '.join(args) + '\\n')\n"
                "if len(args) >= 2 and args[0] == '-t': args = args[2:]\n"
                "os.execvp(args[0], args)\n"
            )
            (tools / "timeout").chmod(0o700)
            (tools / "stat").write_text(
                f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
                "a = sys.argv[1:]\n"
                "fmt = a[0][2:] if a[0].startswith('-c') and a[0] != '-c' else a[1]\n"
                "st = Path(a[-1]).lstat()\n"
                "vals = {'a': format(st.st_mode & 0o777, 'o'), 'u': 0, 'g': 0}\n"
                "for k, v in vals.items(): fmt = fmt.replace('%' + k, str(v))\n"
                "print(fmt)\n"
            )
            (tools / "stat").chmod(0o700)
            (tools / "readlink").write_text(
                f"#!{sys.executable}\nimport os, sys\nprint(os.path.realpath(sys.argv[-1]))\n"
            )
            (tools / "readlink").chmod(0o700)

            def run_case(damage: str | None) -> tuple[int, bool, str]:
                sub = root / f"case-{damage or 'ok'}"
                data = sub / "data"
                ram = sub / "ram"
                ig = ram / "ignition"
                ig.mkdir(parents=True)
                data.mkdir(mode=0o700)
                data.chmod(0o700)
                ram.chmod(0o700)
                capture = sub / "captured.txt"

                flush_bin = ig / "flush"
                flush_bin.write_text(
                    f"#!{sys.executable}\nimport hashlib, sys\nfrom pathlib import Path\n"
                    "assert sys.argv[1] == 'h'\n"
                    "print(hashlib.sha256(Path(sys.argv[2]).read_bytes()).hexdigest())\n"
                )
                flush_bin.chmod(0o700)

                sess_src = (
                    '#!/bin/sh\nif [ "${1:-}" = --diag-body ]; then '
                    "printf 'BODY_OK:%s\\n' \"${2:-}\"; exit 0; fi\n"
                )
                inst_exit = "1" if damage == "install_fail" else "0"
                inst_src = (
                    "#!/bin/sh\n"
                    f'body=$(cat); printf \'%s|%s\\n\' "$2" "$body" > {shlex.quote(str(capture))}\n'
                    f"exit {inst_exit}\n"
                )
                sess_sha = hashlib.sha256(sess_src.encode()).hexdigest()
                inst_sha = hashlib.sha256(inst_src.encode()).hexdigest()
                mf_text = f"{inst_sha}  install\n{sess_sha}  session.sh\n"
                pkg_id = hashlib.sha256(mf_text.encode()).hexdigest()
                pkg_dir = data / "packages" / pkg_id
                pkg_dir.mkdir(parents=True)
                pkg_dir.chmod(0o700)
                (pkg_dir / "install").write_text(inst_src)
                (pkg_dir / "install").chmod(0o700)
                (pkg_dir / "session.sh").write_text(sess_src)
                (pkg_dir / "session.sh").chmod(0o700)
                (pkg_dir / "files.sha256").write_text(mf_text)
                (data / "record").write_text(
                    f"OC1|active|{'a' * 32}|{pkg_id}|{'b' * 64}|{'c' * 64}|-|-|-|3|-|-|-\n"
                )

                if damage == "bad_data_mode":
                    data.chmod(0o755)
                elif damage == "symlink_data":
                    real_d = sub / "real-data"
                    data.rename(real_d)
                    data.symlink_to(real_d)
                elif damage == "symlink_pkg":
                    real_p = sub / "real-pkg"
                    pkg_dir.rename(real_p)
                    pkg_dir.symlink_to(real_p)
                elif damage == "symlink_mf":
                    real_mf = sub / "real-mf"
                    (pkg_dir / "files.sha256").rename(real_mf)
                    (pkg_dir / "files.sha256").symlink_to(real_mf)
                elif damage == "tampered_mf":
                    (pkg_dir / "files.sha256").write_text(mf_text + "\n")
                elif damage == "tampered_install":
                    (pkg_dir / "install").write_text(inst_src + "# tampered\n")
                elif damage == "tampered_session":
                    (pkg_dir / "session.sh").write_text(sess_src + "# tampered\n")
                elif damage == "symlink_flush":
                    real_f = sub / "real-flush"
                    flush_bin.rename(real_f)
                    flush_bin.symlink_to(real_f)
                elif damage == "missing_flush":
                    flush_bin.unlink()

                hook = (ASSETS / "startup-hook.sh").read_text()
                fn_end = hook.index("oc_finish_selection() {")
                fn_src = hook[hook.index("oc_diag_run() {") : fn_end]
                fn_src = fn_src.replace("/tmp/mnt/data_persist/open-connect", str(data))
                fn_src = fn_src.replace("/tmp/open-connect", str(ram))
                fn_src = fn_src.replace("timeout -t ", f"{shlex.quote(str(tools / 'timeout'))} -t ")
                driver = sub / "run_diag.sh"
                driver.write_text(
                    f'export PATH={shlex.quote(str(tools))}:"$PATH"\n'
                    + fn_src
                    + "\noc_diag_run boot\n"
                )
                res = subprocess.run(
                    [*shell, str(driver)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    env={**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"]},
                )
                self.assertEqual(list(ram.glob(".diag-*")), [])
                return (
                    res.returncode,
                    capture.exists(),
                    (capture.read_text().strip() if capture.exists() else ""),
                )

            rc_ok, ran, got = run_case(None)
            self.assertEqual(rc_ok, 0)
            self.assertTrue(ran)
            self.assertEqual(got, "boot|BODY_OK:boot")
            t_calls = timeout_log.read_text().splitlines()
            self.assertTrue(
                any(ln.startswith("-t 15 sh ") and "--diag-body boot" in ln for ln in t_calls),
                t_calls,
            )
            self.assertTrue(
                any(ln.startswith("-t 30 ") and "--write-diag boot" in ln for ln in t_calls),
                t_calls,
            )
            rc_fail, ran_fail, _ = run_case("install_fail")
            self.assertNotEqual(rc_fail, 0)
            self.assertTrue(ran_fail)
            for bad in (
                "bad_data_mode",
                "symlink_data",
                "symlink_pkg",
                "symlink_mf",
                "tampered_mf",
                "tampered_install",
                "tampered_session",
                "symlink_flush",
                "missing_flush",
            ):
                with self.subTest(damage=bad):
                    rc_bad, ran_bad, _ = run_case(bad)
                    self.assertNotEqual(rc_bad, 0, f"oc_diag_run must return non-zero on {bad}")
                    self.assertFalse(ran_bad, f"oc_diag_run must fail closed on {bad}")

    def test_oc_diag_run_prestages_reuses_and_restages_on_pkg_change_or_tamper(self):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            tools = root / "tools"
            tools.mkdir(mode=0o700)
            (tools / "timeout").write_text(
                f"#!{sys.executable}\nimport os, sys\n"
                "args = sys.argv[1:]\n"
                "if len(args) >= 2 and args[0] == '-t': args = args[2:]\n"
                "os.execvp(args[0], args)\n"
            )
            (tools / "timeout").chmod(0o700)
            (tools / "stat").write_text(
                f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
                "a = sys.argv[1:]\n"
                "fmt = a[0][2:] if a[0].startswith('-c') and a[0] != '-c' else a[1]\n"
                "st = Path(a[-1]).lstat()\n"
                "vals = {'a': format(st.st_mode & 0o777, 'o'), 'u': 0, 'g': 0}\n"
                "for k, v in vals.items(): fmt = fmt.replace('%' + k, str(v))\n"
                "print(fmt)\n"
            )
            (tools / "stat").chmod(0o700)
            (tools / "readlink").write_text(
                f"#!{sys.executable}\nimport os, sys\nprint(os.path.realpath(sys.argv[-1]))\n"
            )
            (tools / "readlink").chmod(0o700)

            data = root / "data"
            ram = root / "ram"
            ig = ram / "ignition"
            ig.mkdir(parents=True)
            data.mkdir(mode=0o700)
            data.chmod(0o700)
            ram.chmod(0o700)
            capture = root / "captured.txt"
            flush_log = root / "flush.log"

            flush_bin = ig / "flush"
            flush_bin.write_text(
                f"#!{sys.executable}\nimport hashlib, sys\nfrom pathlib import Path\n"
                "assert sys.argv[1] == 'h'\n"
                f"with open({str(flush_log)!r}, 'a') as f: f.write(sys.argv[2] + '\\n')\n"
                "print(hashlib.sha256(Path(sys.argv[2]).read_bytes()).hexdigest())\n"
            )
            flush_bin.chmod(0o700)

            def install_pkg(tag: str, *, tamper_install: bool = False) -> str:
                sess_src = (
                    f'#!/bin/sh\nif [ "${{1:-}}" = --diag-body ]; then '
                    f"printf '{tag}:%s\\n' \"${{2:-}}\"; exit 0; fi\n"
                )
                inst_src = (
                    "#!/bin/sh\n"
                    f'body=$(cat); printf \'{tag}|%s|%s\\n\' "$2" "$body" > '
                    f"{shlex.quote(str(capture))}\n"
                )
                sess_sha = hashlib.sha256(sess_src.encode()).hexdigest()
                inst_sha = hashlib.sha256(inst_src.encode()).hexdigest()
                mf_text = f"{inst_sha}  install\n{sess_sha}  session.sh\n"
                pkg_id = hashlib.sha256(mf_text.encode()).hexdigest()
                pkg_dir = data / "packages" / pkg_id
                pkg_dir.mkdir(parents=True, exist_ok=True)
                pkg_dir.chmod(0o700)
                (pkg_dir / "install").write_text(
                    inst_src + ("# tampered\n" if tamper_install else "")
                )
                (pkg_dir / "install").chmod(0o700)
                (pkg_dir / "session.sh").write_text(sess_src)
                (pkg_dir / "session.sh").chmod(0o700)
                (pkg_dir / "files.sha256").write_text(mf_text)
                return pkg_id

            def set_active_pkg(pkg_id: str) -> None:
                (data / "record").write_text(
                    f"OC1|active|{'a' * 32}|{pkg_id}|{'b' * 64}|{'c' * 64}|-|-|-|3|-|-|-\n"
                )

            hook = (ASSETS / "startup-hook.sh").read_text()
            fn_end = hook.index("oc_finish_selection() {")
            fn_src = hook[hook.index("oc_diag_run() {") : fn_end]
            fn_src = fn_src.replace("/tmp/mnt/data_persist/open-connect", str(data))
            fn_src = fn_src.replace("/tmp/open-connect", str(ram))
            fn_src = fn_src.replace("timeout -t ", f"{shlex.quote(str(tools / 'timeout'))} -t ")

            def invoke(reason: str) -> tuple[int, str]:
                capture.unlink(missing_ok=True)
                driver = root / "run_diag.sh"
                driver.write_text(
                    f'export PATH={shlex.quote(str(tools))}:"$PATH"\n'
                    + fn_src
                    + f"\noc_diag_run {shlex.quote(reason)}\n"
                )
                res = subprocess.run(
                    [*shell, str(driver)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    env={**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"]},
                )
                self.assertEqual(list(ram.glob(".diag-*")), [])
                return res.returncode, (capture.read_text().strip() if capture.exists() else "")

            pkg1 = install_pkg("PKG1")
            set_active_pkg(pkg1)

            # 1) First call stages diag-bin with 3x SHA-256 and strict modes.
            rc, out = invoke("boot")
            self.assertEqual(rc, 0)
            self.assertEqual(out, "PKG1|boot|PKG1:boot")
            self.assertEqual(len(flush_log.read_text().splitlines()), 3)
            diag_bin = ram / "diag-bin"
            self.assertTrue(diag_bin.is_dir() and not diag_bin.is_symlink())
            self.assertEqual(diag_bin.stat().st_mode & 0o777, 0o700)
            self.assertEqual((diag_bin / "install").stat().st_mode & 0o777, 0o700)
            self.assertEqual((diag_bin / "session.sh").stat().st_mode & 0o777, 0o700)
            self.assertEqual((diag_bin / "pkg").stat().st_mode & 0o777, 0o600)
            self.assertEqual((diag_bin / "pkg").read_text(), f"{pkg1}\n")

            # 2) Subsequent periodic and acc_off calls reuse diag-bin with 0 SHA-256 calls.
            rc_per, out_per = invoke("periodic")
            self.assertEqual(rc_per, 0)
            self.assertEqual(out_per, "PKG1|periodic|PKG1:periodic")
            rc_off, out_off = invoke("acc_off")
            self.assertEqual(rc_off, 0)
            self.assertEqual(out_off, "PKG1|acc_off|PKG1:acc_off")
            self.assertEqual(len(flush_log.read_text().splitlines()), 3)

            # 3) Package update changes record hash -> re-stages with 3x SHA-256, then caches.
            pkg2 = install_pkg("PKG2")
            set_active_pkg(pkg2)
            rc_up, out_up = invoke("periodic")
            self.assertEqual(rc_up, 0)
            self.assertEqual(out_up, "PKG2|periodic|PKG2:periodic")
            self.assertEqual(len(flush_log.read_text().splitlines()), 6)
            self.assertEqual((diag_bin / "pkg").read_text(), f"{pkg2}\n")
            rc_up2, out_up2 = invoke("acc_off")
            self.assertEqual(rc_up2, 0)
            self.assertEqual(out_up2, "PKG2|acc_off|PKG2:acc_off")
            self.assertEqual(len(flush_log.read_text().splitlines()), 6)

            # 4) Tampered package update fails closed and leaves previous valid diag-bin intact.
            pkg3 = install_pkg("PKG3", tamper_install=True)
            set_active_pkg(pkg3)
            rc_bad_up, out_bad_up = invoke("periodic")
            self.assertNotEqual(rc_bad_up, 0)
            self.assertEqual(out_bad_up, "")
            self.assertEqual((diag_bin / "pkg").read_text(), f"{pkg2}\n")
            set_active_pkg(pkg2)

            # 5) Tampered/symlinked diag-bin or ram states must always fail closed.
            canary = root / "canary.txt"
            canary.write_text("KEEP")
            evil_sh = root / "evil.sh"
            evil_sh.write_text(f"#!/bin/sh\necho EVIL > {shlex.quote(str(capture))}\n")
            evil_sh.chmod(0o700)

            def reset_staged_pkg2() -> None:
                ram.chmod(0o700)
                if diag_bin.is_symlink():
                    diag_bin.unlink()
                elif diag_bin.is_file():
                    diag_bin.unlink()
                elif diag_bin.is_dir():
                    shutil.rmtree(diag_bin)
                rc_r, _ = invoke("boot")
                self.assertEqual(rc_r, 0)

            for case in (
                "bad_ram_mode",
                "symlink_diag_bin",
                "file_diag_bin",
                "bad_dir_mode",
                "symlink_install",
                "bad_install_mode",
                "symlink_session",
                "bad_session_mode",
                "symlink_pkg",
                "bad_pkg_mode",
                "corrupt_pkg",
                "multiline_pkg",
                "empty_pkg",
                "missing_pkg",
            ):
                with self.subTest(tamper=case):
                    reset_staged_pkg2()
                    if case == "bad_ram_mode":
                        ram.chmod(0o755)
                    elif case == "symlink_diag_bin":
                        real_b = root / "real-diag-bin"
                        if real_b.exists():
                            shutil.rmtree(real_b)
                        diag_bin.rename(real_b)
                        diag_bin.symlink_to(real_b)
                    elif case == "file_diag_bin":
                        shutil.rmtree(diag_bin)
                        diag_bin.write_text("not-a-dir\n")
                    elif case == "bad_dir_mode":
                        diag_bin.chmod(0o755)
                    elif case == "symlink_install":
                        (diag_bin / "install").unlink()
                        (diag_bin / "install").symlink_to(evil_sh)
                    elif case == "bad_install_mode":
                        (diag_bin / "install").chmod(0o755)
                    elif case == "symlink_session":
                        (diag_bin / "session.sh").unlink()
                        (diag_bin / "session.sh").symlink_to(evil_sh)
                    elif case == "bad_session_mode":
                        (diag_bin / "session.sh").chmod(0o755)
                    elif case == "symlink_pkg":
                        (diag_bin / "pkg").unlink()
                        (diag_bin / "pkg").symlink_to(canary)
                    elif case == "bad_pkg_mode":
                        (diag_bin / "pkg").chmod(0o644)
                    elif case == "corrupt_pkg":
                        (diag_bin / "pkg").write_text("not-a-hash\n")
                    elif case == "multiline_pkg":
                        (diag_bin / "pkg").write_text(f"{pkg2}\nextra\n")
                    elif case == "empty_pkg":
                        (diag_bin / "pkg").write_text("")
                    elif case == "missing_pkg":
                        (diag_bin / "pkg").unlink()

                    rc_t, out_t = invoke("periodic")
                    self.assertNotEqual(rc_t, 0, f"must fail closed on {case}")
                    self.assertEqual(out_t, "", f"must not execute on {case}")
                    self.assertEqual(canary.read_text(), "KEEP")
                    ram.chmod(0o700)

    def test_diag_watcher_runs_on_normal_and_oc_stock_and_exits_on_boot_id_removal(self):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]
        for oc_rc in (0, 2):
            with self.subTest(oc_result=oc_rc), tempfile.TemporaryDirectory() as td:
                root = Path(td).resolve()
                ram = root / "ram"
                ig = ram / "ignition"
                ig.mkdir(parents=True)
                (ram / "boot-id").symlink_to("12345678-1234-1234-1234-123456789abc")
                mnt_sda1 = root / "mnt/sda1"
                mnt_sda1.mkdir(parents=True)
                (mnt_sda1 / "open-connect-log").write_text("")
                acc_val = root / "acc_value"
                acc_val.write_text("1\n")
                events_log = root / "events.log"
                pid_file = root / "watcher.pid"

                hook = (ASSETS / "startup-hook.sh").read_text()
                start = hook.index("oc_finish_selection() {")
                end = hook.index('\n        if test "$oc_result" = 95', start)
                fn_src = hook[start:end]
                fn_src = fn_src.replace("/tmp/open-connect", str(ram))
                fn_src = fn_src.replace(
                    "/tmp/mnt/$v/open-connect-log", f"{mnt_sda1.parent}/$v/open-connect-log"
                )
                fn_src = fn_src.replace("/sys/class/gpio/ACC_Sense/value", str(acc_val))
                # Standalone BusyBox runs built-in sleep without searching PATH.
                fn_src = fn_src.replace("sleep 2", shlex.quote(str(self._sleep_shim)))
                fn_src = fn_src.replace("sleep 1", shlex.quote(str(self._sleep_shim)))
                fn_src = fn_src.replace(
                    "done\n                        ) </dev/null >/dev/null 2>&1 &",
                    f"done\n                        ) </dev/null >/dev/null 2>&1 &\n"
                    f"                        printf '%s\\n' \"$!\" > {shlex.quote(str(pid_file))}",
                )
                driver = root / "watch.sh"
                driver.write_text(
                    f'oc_diag_run(){{ printf "%s\\n" "$1" >> {shlex.quote(str(events_log))}; }}\n'
                    f"oc_result={oc_rc}\n" + fn_src + "\noc_finish_selection\n"
                )
                res = subprocess.run(
                    [*shell, str(driver)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                wpid = int(pid_file.read_text().strip())
                try:
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline:
                        if events_log.exists() and "boot" in events_log.read_text().splitlines():
                            break
                        time.sleep(0.02)
                    self.assertIn("boot", events_log.read_text().splitlines())
                    # ACC 1 -> 0 triggers acc_off capture.
                    acc_val.write_text("0\n")
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline:
                        if "acc_off" in events_log.read_text().splitlines():
                            break
                        time.sleep(0.02)
                    self.assertIn("acc_off", events_log.read_text().splitlines())
                    # Verify watcher process is genuinely alive BEFORE unlinking boot-id.
                    os.kill(wpid, 0)
                    # Removing boot-id exits the watcher cleanly.
                    (ram / "boot-id").unlink()
                    deadline = time.monotonic() + 3.0
                    exited = False
                    while time.monotonic() < deadline:
                        try:
                            os.kill(wpid, 0)
                        except ProcessLookupError:
                            exited = True
                            break
                        time.sleep(0.02)
                    self.assertTrue(exited, f"watcher pid {wpid} did not exit after boot-id unlink")
                finally:
                    try:
                        os.kill(wpid, 9)
                    except ProcessLookupError:
                        pass

    def test_diag_watcher_retries_boot_until_success_and_caps_broken_drive(self):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]

        def run_watcher_scenario(fail_limit: int, *, replug: bool = False):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td).resolve()
                ram = root / "ram"
                (ram / "ignition").mkdir(parents=True)
                (ram / "boot-id").symlink_to("12345678-1234-1234-1234-123456789abc")
                mnt_sda1 = root / "mnt/sda1"
                mnt_sda1.mkdir(parents=True)
                sentinel = mnt_sda1 / "open-connect-log"
                sentinel.write_text("")
                acc_val = root / "acc_value"
                acc_val.write_text("0\n")
                events_log = root / "events.log"
                ticks_log = root / "ticks.log"
                count_file = root / "boot.count"
                count_file.write_text("0\n")
                pid_file = root / "watcher.pid"

                def tick_count() -> int:
                    return len(ticks_log.read_text().splitlines()) if ticks_log.exists() else 0

                def wait_ticks(target: int, timeout: float = 3.0) -> None:
                    dl = time.monotonic() + timeout
                    while time.monotonic() < dl:
                        if tick_count() >= target:
                            return
                        time.sleep(0.01)
                    self.fail(f"watcher reached {tick_count()} ticks, expected >= {target}")

                hook = (ASSETS / "startup-hook.sh").read_text()
                start = hook.index("oc_finish_selection() {")
                end = hook.index('\n        if test "$oc_result" = 95', start)
                fn_src = hook[start:end]
                fn_src = fn_src.replace("/tmp/open-connect", str(ram))
                fn_src = fn_src.replace(
                    "/tmp/mnt/$v/open-connect-log", f"{mnt_sda1.parent}/$v/open-connect-log"
                )
                fn_src = fn_src.replace("/sys/class/gpio/ACC_Sense/value", str(acc_val))
                fn_src = fn_src.replace(
                    "sleep 2",
                    f"{shlex.quote(str(self._sleep_shim))} {shlex.quote(str(ticks_log))}",
                )
                fn_src = fn_src.replace(
                    "done\n                        ) </dev/null >/dev/null 2>&1 &",
                    f"done\n                        ) </dev/null >/dev/null 2>&1 &\n"
                    f"                        printf '%s\\n' \"$!\" > {shlex.quote(str(pid_file))}",
                )
                stub = (
                    "oc_diag_run() {\n"
                    f"  read -r c < {shlex.quote(str(count_file))}\n"
                    "  c=$((c + 1))\n"
                    f'  printf "%s\\n" "$c" > {shlex.quote(str(count_file))}\n'
                    f'  printf "%s:%s\\n" "$1" "$c" >> {shlex.quote(str(events_log))}\n'
                    f'  [ "$c" -gt {fail_limit} ]\n'
                    "}\n"
                )
                driver = root / "watch.sh"
                driver.write_text(stub + "oc_result=0\n" + fn_src + "\noc_finish_selection\n")
                res = subprocess.run(
                    [*shell, str(driver)], capture_output=True, text=True, timeout=10
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                wpid = int(pid_file.read_text().strip())
                try:
                    expected_first = 3 if fail_limit == 2 else 5
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline:
                        lines = events_log.read_text().splitlines() if events_log.exists() else []
                        if len(lines) >= expected_first:
                            break
                        time.sleep(0.01)
                    # Wait deterministically for several extra ticks to verify no further retries.
                    wait_ticks(tick_count() + 3)
                    before_replug = (
                        events_log.read_text().splitlines() if events_log.exists() else []
                    )
                    after_replug = before_replug
                    if replug:
                        sentinel.unlink()
                        # Waiting +2 ticks after unlink guarantees at least one full loop
                        # iteration evaluated has_usb=0 before sentinel is recreated.
                        wait_ticks(tick_count() + 2)
                        sentinel.write_text("")
                        deadline = time.monotonic() + 3.0
                        while time.monotonic() < deadline:
                            after_replug = events_log.read_text().splitlines()
                            if len(after_replug) > len(before_replug):
                                break
                            time.sleep(0.01)
                    (ram / "boot-id").unlink()
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline:
                        try:
                            os.kill(wpid, 0)
                        except ProcessLookupError:
                            break
                        time.sleep(0.01)
                    return before_replug, after_replug
                finally:
                    try:
                        os.kill(wpid, 9)
                    except ProcessLookupError:
                        pass

        # 1) Transient failure twice -> succeeds on 3rd attempt and latches usb_seen=1.
        transient, _ = run_watcher_scenario(fail_limit=2)
        self.assertEqual(transient, ["boot:1", "boot:2", "boot:3"])

        # 2) Permanently failing drive -> caps at 5 attempts, then resets on USB unplug/replug.
        capped, replugged = run_watcher_scenario(fail_limit=99, replug=True)
        self.assertEqual(capped, ["boot:1", "boot:2", "boot:3", "boot:4", "boot:5"])
        self.assertGreater(len(replugged), 5)

    def test_diag_watcher_prioritizes_acc_off_over_boot_retry(self):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]

        for mode in ("after_failed_boot", "usb_inserted_on_acc_off"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as td:
                root = Path(td).resolve()
                ram = root / "ram"
                (ram / "ignition").mkdir(parents=True)
                (ram / "boot-id").symlink_to("12345678-1234-1234-1234-123456789abc")
                mnt_sda1 = root / "mnt/sda1"
                mnt_sda1.mkdir(parents=True)
                sentinel = mnt_sda1 / "open-connect-log"
                if mode == "after_failed_boot":
                    sentinel.write_text("")
                acc_val = root / "acc_value"
                acc_val.write_text("1\n")
                events_log = root / "events.log"
                ticks_log = root / "ticks.log"
                pid_file = root / "watcher.pid"

                def tick_count() -> int:
                    return len(ticks_log.read_text().splitlines()) if ticks_log.exists() else 0

                hook = (ASSETS / "startup-hook.sh").read_text()
                start = hook.index("oc_finish_selection() {")
                end = hook.index('\n        if test "$oc_result" = 95', start)
                fn_src = hook[start:end]
                fn_src = fn_src.replace("/tmp/open-connect", str(ram))
                fn_src = fn_src.replace(
                    "/tmp/mnt/$v/open-connect-log", f"{mnt_sda1.parent}/$v/open-connect-log"
                )
                fn_src = fn_src.replace("/sys/class/gpio/ACC_Sense/value", str(acc_val))
                fn_src = fn_src.replace(
                    "sleep 2",
                    f"{shlex.quote(str(self._sleep_shim))} {shlex.quote(str(ticks_log))}",
                )
                fn_src = fn_src.replace("sleep 1", shlex.quote(str(self._sleep_shim)))
                fn_src = fn_src.replace(
                    "done\n                        ) </dev/null >/dev/null 2>&1 &",
                    f"done\n                        ) </dev/null >/dev/null 2>&1 &\n"
                    f"                        printf '%s\\n' \"$!\" > {shlex.quote(str(pid_file))}",
                )
                if mode == "after_failed_boot":
                    # On the first boot attempt (while acc=1 was already read for tick 1),
                    # drop ACC to 0 and fail boot so tick 2 sees acc=0 && acc_on=1 && usb_seen=0.
                    stub = (
                        "oc_diag_run() {\n"
                        f'  printf "%s\\n" "$1" >> {shlex.quote(str(events_log))}\n'
                        '  if [ "$1" = boot ]; then\n'
                        f'    printf "0\\n" > {shlex.quote(str(acc_val))}\n'
                        "    return 1\n"
                        "  fi\n"
                        "  return 0\n"
                        "}\n"
                    )
                else:
                    stub = (
                        "oc_diag_run() {\n"
                        f'  printf "%s\\n" "$1" >> {shlex.quote(str(events_log))}\n'
                        "  return 0\n"
                        "}\n"
                    )
                driver = root / "watch.sh"
                driver.write_text(stub + "oc_result=0\n" + fn_src + "\noc_finish_selection\n")
                res = subprocess.run(
                    [*shell, str(driver)], capture_output=True, text=True, timeout=10
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                wpid = int(pid_file.read_text().strip())
                try:
                    if mode == "usb_inserted_on_acc_off":
                        # Wait until watcher has latched acc_on=1 with no USB inserted.
                        deadline = time.monotonic() + 3.0
                        while time.monotonic() < deadline and tick_count() < 2:
                            time.sleep(0.01)
                        self.assertGreaterEqual(tick_count(), 2)
                        # Drop ACC first, then insert USB so the first tick with USB sees acc=0.
                        acc_val.write_text("0\n")
                        sentinel.write_text("")
                    deadline = time.monotonic() + 3.0
                    events: list[str] = []
                    while time.monotonic() < deadline:
                        events = events_log.read_text().splitlines() if events_log.exists() else []
                        if "acc_off" in events:
                            break
                        time.sleep(0.01)
                    if mode == "after_failed_boot":
                        # Verify post-acc_off ticks with acc=0 and usb_seen=0 do not trigger a slow boot retry.
                        post_tick = tick_count()
                        deadline = time.monotonic() + 3.0
                        while time.monotonic() < deadline and tick_count() < post_tick + 3:
                            time.sleep(0.01)
                        events = events_log.read_text().splitlines() if events_log.exists() else []
                        self.assertEqual(events, ["boot", "acc_off"])
                    else:
                        post_tick = tick_count()
                        deadline = time.monotonic() + 3.0
                        while time.monotonic() < deadline and tick_count() < post_tick + 3:
                            time.sleep(0.01)
                        events = events_log.read_text().splitlines() if events_log.exists() else []
                        self.assertEqual(events, ["acc_off"])
                    (ram / "boot-id").unlink()
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline:
                        try:
                            os.kill(wpid, 0)
                        except ProcessLookupError:
                            break
                        time.sleep(0.01)
                finally:
                    try:
                        os.kill(wpid, 9)
                    except ProcessLookupError:
                        pass

    def test_diag_watcher_debounces_acc_dip_and_runs_periodic_at_30_ticks(self):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]
        hook_src = (ASSETS / "startup-hook.sh").read_text()
        self.assertIn("sleep 2", hook_src)
        self.assertIn("sleep 1", hook_src)
        self.assertNotIn("sleep 5", hook_src)
        self.assertNotIn("acc_low", hook_src)
        self.assertIn('"$ticks" -ge 30', hook_src)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram = root / "ram"
            (ram / "ignition").mkdir(parents=True)
            (ram / "boot-id").symlink_to("12345678-1234-1234-1234-123456789abc")
            mnt_sda1 = root / "mnt/sda1"
            mnt_sda1.mkdir(parents=True)
            (mnt_sda1 / "open-connect-log").write_text("")
            acc_val = root / "acc_value"
            acc_val.write_text("1\n")
            events_log = root / "events.log"
            confirms_log = root / "confirms.log"
            step_file = root / "step.count"
            step_file.write_text("0\n")
            pid_file = root / "watcher.pid"

            # Deterministic step-driven sleep shim: advances ACC state at exact poll and
            # 1-second confirmation boundaries without wall-clock races:
            #   step 2 (sleep 2) -> drop ACC to 0 (transient GPIO glitch / starter-crank dip)
            #   step 2 (sleep 1) -> restore ACC to 1 during 1 s confirmation (0 -> 1 rejected)
            #   steps 3..30 -> ACC stays 1 until ticks reaches 30 -> emits periodic once
            #   step 33 (sleep 2) -> drop ACC to 0 and keep it 0 across sleep 1 (0 -> 0) ->
            #                        emits acc_off immediately on step 33
            #   step 34 (sleep 2) -> ACC stays 0 with acc_off_sent=1 -> no duplicate acc_off
            #   step 35 (sleep 2) -> unlink boot-id so watcher exits cleanly
            step_sleep = root / "step-sleep"
            step_sleep.write_text(
                "#!/bin/sh\n"
                f"read -r s < {shlex.quote(str(step_file))}\n"
                'if [ "$1" = 1 ]; then\n'
                f'  printf "confirm@%s\\n" "$s" >> {shlex.quote(str(confirms_log))}\n'
                '  if [ "$s" -eq 2 ]; then\n'
                f'    printf "1\\n" > {shlex.quote(str(acc_val))}\n'
                "  fi\n"
                "  exit 0\n"
                "fi\n"
                "s=$((s + 1))\n"
                f'printf "%s\\n" "$s" > {shlex.quote(str(step_file))}\n'
                'if [ "$s" -eq 2 ] || [ "$s" -eq 33 ]; then\n'
                f'  printf "0\\n" > {shlex.quote(str(acc_val))}\n'
                'elif [ "$s" -ge 35 ]; then\n'
                f"  rm -f {shlex.quote(str(ram / 'boot-id'))}\n"
                "fi\n"
            )
            step_sleep.chmod(0o700)

            start = hook_src.index("oc_finish_selection() {")
            end = hook_src.index('\n        if test "$oc_result" = 95', start)
            fn_src = hook_src[start:end]
            fn_src = fn_src.replace("/tmp/open-connect", str(ram))
            fn_src = fn_src.replace(
                "/tmp/mnt/$v/open-connect-log", f"{mnt_sda1.parent}/$v/open-connect-log"
            )
            fn_src = fn_src.replace("/sys/class/gpio/ACC_Sense/value", str(acc_val))
            fn_src = fn_src.replace("sleep 2", f"{shlex.quote(str(step_sleep))} 2")
            fn_src = fn_src.replace("sleep 1", f"{shlex.quote(str(step_sleep))} 1")
            fn_src = fn_src.replace(
                "done\n                        ) </dev/null >/dev/null 2>&1 &",
                f"done\n                        ) </dev/null >/dev/null 2>&1 &\n"
                f"                        printf '%s\\n' \"$!\" > {shlex.quote(str(pid_file))}",
            )
            stub = (
                "oc_diag_run() {\n"
                f"  read -r s < {shlex.quote(str(step_file))}\n"
                f'  printf "%s@%s\\n" "$1" "$s" >> {shlex.quote(str(events_log))}\n'
                "  return 0\n"
                "}\n"
            )
            driver = root / "watch.sh"
            driver.write_text(stub + "oc_result=0\n" + fn_src + "\noc_finish_selection\n")
            res = subprocess.run([*shell, str(driver)], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr)
            wpid = int(pid_file.read_text().strip())
            try:
                deadline = time.monotonic() + 5.0
                exited = False
                while time.monotonic() < deadline:
                    try:
                        os.kill(wpid, 0)
                    except ProcessLookupError:
                        exited = True
                        break
                    time.sleep(0.01)
                self.assertTrue(exited, f"watcher pid {wpid} did not exit cleanly")
                events = events_log.read_text().splitlines()
                confirms = confirms_log.read_text().splitlines()
                # Step 0: boot (ticks=1); step 1: ticks=2;
                # step 2: acc=0 -> sleep 1 -> acc=1 (glitch rejected, no acc_off);
                # steps 3..30: 28 more acc=1 ticks -> ticks=30 on step 30 -> periodic;
                # step 33: acc=0 -> sleep 1 -> acc=0 -> fast acc_off on the same tick;
                # step 34: acc=0 with acc_off_sent=1 -> no sleep 1 and no duplicate acc_off.
                self.assertEqual(events, ["boot@0", "periodic@30", "acc_off@33"])
                self.assertEqual(confirms, ["confirm@2", "confirm@33"])
            finally:
                try:
                    os.kill(wpid, 9)
                except ProcessLookupError:
                    pass

    def test_diag_watcher_fast_acc_off_glitch_rejection_and_confirmation(self):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]
        hook_src = (ASSETS / "startup-hook.sh").read_text()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram = root / "ram"
            (ram / "ignition").mkdir(parents=True)
            (ram / "boot-id").symlink_to("12345678-1234-1234-1234-123456789abc")
            mnt_sda1 = root / "mnt/sda1"
            mnt_sda1.mkdir(parents=True)
            (mnt_sda1 / "open-connect-log").write_text("")
            acc_val = root / "acc_value"
            # Start at 0 (door-open boot): acc_on=0 so no confirmation sleep or acc_off yet.
            acc_val.write_text("0\n")
            events_log = root / "events.log"
            confirms_log = root / "confirms.log"
            step_file = root / "step.count"
            step_file.write_text("0\n")
            pid_file = root / "watcher.pid"

            # Step schedule:
            #   step 0: acc=0 (acc_on=0) -> boot, no confirm
            #   step 1: acc=1 -> latches acc_on=1
            #   step 2: acc=0 -> sleep 1 flips acc=1 (0->1 glitch #1 rejected)
            #   step 3: acc=0 -> sleep 1 flips acc=1 (0->1 back-to-back glitch #2 rejected)
            #   step 4: acc=0 -> sleep 1 removes acc_val (0->unreadable fails closed)
            #   step 5: acc=0 -> sleep 1 leaves acc=0 (0->0 fast confirm -> acc_off@5)
            #   step 6: acc=0 -> acc_off_sent=1 (no confirm, no duplicate)
            #   step 7: acc=1 -> re-arms acc_off_sent=0
            #   step 8: acc=0 -> sleep 1 leaves acc=0 (0->0 fast confirm -> acc_off@8)
            #   step 9: unlink boot-id -> clean exit
            step_sleep = root / "step-sleep"
            step_sleep.write_text(
                "#!/bin/sh\n"
                f"read -r s < {shlex.quote(str(step_file))}\n"
                'if [ "$1" = 1 ]; then\n'
                f'  printf "confirm@%s\\n" "$s" >> {shlex.quote(str(confirms_log))}\n'
                '  if [ "$s" -eq 2 ] || [ "$s" -eq 3 ]; then\n'
                f'    printf "1\\n" > {shlex.quote(str(acc_val))}\n'
                '  elif [ "$s" -eq 4 ]; then\n'
                f"    rm -f {shlex.quote(str(acc_val))}\n"
                "  fi\n"
                "  exit 0\n"
                "fi\n"
                "s=$((s + 1))\n"
                f'printf "%s\\n" "$s" > {shlex.quote(str(step_file))}\n'
                'if [ "$s" -eq 1 ] || [ "$s" -eq 7 ]; then\n'
                f'  printf "1\\n" > {shlex.quote(str(acc_val))}\n'
                'elif [ "$s" -eq 2 ] || [ "$s" -eq 3 ] || [ "$s" -eq 4 ] || [ "$s" -eq 5 ] || [ "$s" -eq 8 ]; then\n'
                f'  printf "0\\n" > {shlex.quote(str(acc_val))}\n'
                'elif [ "$s" -ge 9 ]; then\n'
                f"  rm -f {shlex.quote(str(ram / 'boot-id'))}\n"
                "fi\n"
            )
            step_sleep.chmod(0o700)

            start = hook_src.index("oc_finish_selection() {")
            end = hook_src.index('\n        if test "$oc_result" = 95', start)
            fn_src = hook_src[start:end]
            fn_src = fn_src.replace("/tmp/open-connect", str(ram))
            fn_src = fn_src.replace(
                "/tmp/mnt/$v/open-connect-log", f"{mnt_sda1.parent}/$v/open-connect-log"
            )
            fn_src = fn_src.replace("/sys/class/gpio/ACC_Sense/value", str(acc_val))
            fn_src = fn_src.replace("sleep 2", f"{shlex.quote(str(step_sleep))} 2")
            fn_src = fn_src.replace("sleep 1", f"{shlex.quote(str(step_sleep))} 1")
            fn_src = fn_src.replace(
                "done\n                        ) </dev/null >/dev/null 2>&1 &",
                f"done\n                        ) </dev/null >/dev/null 2>&1 &\n"
                f"                        printf '%s\\n' \"$!\" > {shlex.quote(str(pid_file))}",
            )
            stub = (
                "oc_diag_run() {\n"
                f"  read -r s < {shlex.quote(str(step_file))}\n"
                f'  printf "%s@%s\\n" "$1" "$s" >> {shlex.quote(str(events_log))}\n'
                "  return 0\n"
                "}\n"
            )
            driver = root / "watch.sh"
            driver.write_text(stub + "oc_result=0\n" + fn_src + "\noc_finish_selection\n")
            res = subprocess.run([*shell, str(driver)], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr)
            wpid = int(pid_file.read_text().strip())
            try:
                deadline = time.monotonic() + 5.0
                exited = False
                while time.monotonic() < deadline:
                    try:
                        os.kill(wpid, 0)
                    except ProcessLookupError:
                        exited = True
                        break
                    time.sleep(0.01)
                self.assertTrue(exited, f"watcher pid {wpid} did not exit cleanly")
                self.assertEqual(
                    events_log.read_text().splitlines(),
                    ["boot@0", "acc_off@5", "acc_off@8"],
                )
                self.assertEqual(
                    confirms_log.read_text().splitlines(),
                    ["confirm@2", "confirm@3", "confirm@4", "confirm@5", "confirm@8"],
                )
            finally:
                try:
                    os.kill(wpid, 9)
                except ProcessLookupError:
                    pass

    def test_diag_watcher_arms_disarms_and_handles_mark_req_security_cooldown_and_ticks_reset(self):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]
        hook_src = (ASSETS / "startup-hook.sh").read_text()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram = root / "ram"
            (ram / "ignition").mkdir(parents=True)
            ram.chmod(0o700)
            (ram / "boot-id").symlink_to("12345678-1234-1234-1234-123456789abc")
            mnt_sda1 = root / "mnt/sda1"
            mnt_sda1.mkdir(parents=True)
            sentinel = mnt_sda1 / "open-connect-log"
            acc_val = root / "acc_value"
            acc_val.write_text("1\n")
            uptime = root / "uptime"
            uptime.write_text("100.00 50.00\n")
            canary = root / "canary.txt"
            canary.write_text("KEEP")
            bad_owner_flag = root / "bad_owner.flag"

            # Pre-seed stale diag-armed and diag-mark.req while has_usb=0.
            (ram / "diag-armed").write_text("")
            (ram / "diag-armed").chmod(0o600)
            (ram / "diag-mark.req").write_text("1\n")
            (ram / "diag-mark.req").chmod(0o600)

            tools = root / "tools"
            tools.mkdir(mode=0o700)
            logger_log = root / "logger.log"
            (tools / "stat").write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                "from pathlib import Path\n"
                "a = sys.argv[1:]\n"
                "fmt = a[0][2:] if a[0].startswith('-c') and a[0] != '-c' else a[1]\n"
                "p = Path(a[-1])\n"
                "st = p.lstat()\n"
                f"bad_owner = Path({str(bad_owner_flag)!r}).exists() and p.name == 'diag-mark.req'\n"
                "vals = {\n"
                "    'a': format(st.st_mode & 0o777, 'o'),\n"
                "    'u': 1000 if bad_owner else 0,\n"
                "    'g': 1000 if bad_owner else 0,\n"
                "}\n"
                "for k, v in vals.items(): fmt = fmt.replace('%' + k, str(v))\n"
                "print(fmt)\n"
            )
            (tools / "stat").chmod(0o700)
            (tools / "logger").write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                f"with open({str(logger_log)!r}, 'a') as f:\n"
                "    f.write('|'.join(sys.argv[1:]) + '\\n')\n"
            )
            (tools / "logger").chmod(0o700)

            events_log = root / "events.log"
            checks_log = root / "checks.log"
            step_file = root / "step.count"
            step_file.write_text("0\n")
            pid_file = root / "watcher.pid"

            step_sleep = root / "step-sleep"
            step_sleep.write_text(
                f"#!{sys.executable}\n"
                "import os, sys\n"
                "from pathlib import Path\n"
                f"ram = Path({str(ram)!r})\n"
                f"sentinel = Path({str(sentinel)!r})\n"
                f"uptime = Path({str(uptime)!r})\n"
                f"canary = Path({str(canary)!r})\n"
                f"bad_owner = Path({str(bad_owner_flag)!r})\n"
                f"checks = Path({str(checks_log)!r})\n"
                f"step_f = Path({str(step_file)!r})\n"
                "s = int(step_f.read_text().strip())\n"
                "armed = ram / 'diag-armed'\n"
                "req = ram / 'diag-mark.req'\n"
                "if s == 0:\n"
                "    assert not armed.exists() and not armed.is_symlink(), 'stale diag-armed kept'\n"
                "    assert not req.exists() and not req.is_symlink(), 'stale diag-mark.req kept'\n"
                "    armed.symlink_to(canary)\n"
                "    sentinel.write_text('')\n"
                "    checks.open('a').write('s0:disarmed_clean\\n')\n"
                "elif s == 1:\n"
                "    assert armed.is_file() and not armed.is_symlink()\n"
                "    assert (armed.lstat().st_mode & 0o777) == 0o600\n"
                "    assert canary.read_text() == 'KEEP'\n"
                "    req.symlink_to(canary)\n"
                "    checks.open('a').write('s1:armed_0600\\n')\n"
                "elif s == 2:\n"
                "    assert not req.exists() and not req.is_symlink()\n"
                "    assert canary.read_text() == 'KEEP'\n"
                "    req.write_text('2\\n')\n"
                "    req.chmod(0o644)\n"
                "    checks.open('a').write('s2:symlink_rejected\\n')\n"
                "elif s == 3:\n"
                "    assert not req.exists()\n"
                "    req.write_text('3\\n')\n"
                "    req.chmod(0o600)\n"
                "    bad_owner.write_text('1')\n"
                "    checks.open('a').write('s3:mode644_rejected\\n')\n"
                "elif s == 4:\n"
                "    assert not req.exists()\n"
                "    bad_owner.unlink(missing_ok=True)\n"
                "    checks.open('a').write('s4:owner_rejected\\n')\n"
                "elif s == 28:\n"
                "    uptime.write_text('200.00 50.00\\n')\n"
                "    req.write_text('200000\\n')\n"
                "    req.chmod(0o600)\n"
                "elif s == 29:\n"
                "    assert not req.exists()\n"
                "    checks.open('a').write('s29:mark1_done\\n')\n"
                "elif s == 30:\n"
                "    uptime.write_text('215.00 50.00\\n')\n"
                "    req.write_text('215000\\n')\n"
                "    req.chmod(0o600)\n"
                "elif s == 31:\n"
                "    assert not req.exists()\n"
                "    uptime.write_text('220.00 50.00\\n')\n"
                "    req.write_text('220000\\n')\n"
                "    req.chmod(0o600)\n"
                "    checks.open('a').write('s31:cooldown_suppressed\\n')\n"
                "elif s == 32:\n"
                "    assert not req.exists()\n"
                "    sentinel.unlink()\n"
                "    req.write_text('stale\\n')\n"
                "    req.chmod(0o600)\n"
                "    checks.open('a').write('s32:mark2_done\\n')\n"
                "elif s == 33:\n"
                "    assert not armed.exists() and not armed.is_symlink()\n"
                "    assert not req.exists() and not req.is_symlink()\n"
                "    checks.open('a').write('s33:unplug_disarmed\\n')\n"
                "    (ram / 'boot-id').unlink()\n"
                "step_f.write_text(f'{s + 1}\\n')\n"
            )
            step_sleep.chmod(0o700)

            start = hook_src.index("oc_finish_selection() {")
            end = hook_src.index('\n        if test "$oc_result" = 95', start)
            fn_src = hook_src[start:end]
            fn_src = fn_src.replace(
                "PATH=/usr/bin:/bin:/usr/sbin:/sbin",
                f"PATH={shlex.quote(str(tools))}:/usr/bin:/bin:/usr/sbin:/sbin",
            )
            fn_src = fn_src.replace("/tmp/open-connect", str(ram))
            fn_src = fn_src.replace(
                "/tmp/mnt/$v/open-connect-log", f"{mnt_sda1.parent}/$v/open-connect-log"
            )
            fn_src = fn_src.replace("/sys/class/gpio/ACC_Sense/value", str(acc_val))
            fn_src = fn_src.replace("/proc/uptime", str(uptime))
            fn_src = fn_src.replace("sleep 2", f"{shlex.quote(str(step_sleep))} 2")
            fn_src = fn_src.replace("sleep 1", f"{shlex.quote(str(step_sleep))} 1")
            fn_src = fn_src.replace(
                "done\n                        ) </dev/null >/dev/null 2>&1 &",
                f"done\n                        ) </dev/null >/dev/null 2>&1 &\n"
                f"                        printf '%s\\n' \"$!\" > {shlex.quote(str(pid_file))}",
            )
            stub = (
                "oc_diag_run() {\n"
                f"  read -r s < {shlex.quote(str(step_file))}\n"
                f'  if [ "$1" = mark ] && [ -e {shlex.quote(str(ram / "diag-mark.req"))} ]; then\n'
                f'    printf "mark@%s:STILL_EXISTS\\n" "$s" >> {shlex.quote(str(events_log))}\n'
                "  else\n"
                f'    printf "%s@%s\\n" "$1" "$s" >> {shlex.quote(str(events_log))}\n'
                "  fi\n"
                "  return 0\n"
                "}\n"
            )
            driver = root / "watch.sh"
            driver.write_text(stub + "oc_result=0\n" + fn_src + "\noc_finish_selection\n")
            res = subprocess.run([*shell, str(driver)], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr)
            wpid = int(pid_file.read_text().strip())
            try:
                deadline = time.monotonic() + 5.0
                exited = False
                while time.monotonic() < deadline:
                    try:
                        os.kill(wpid, 0)
                    except ProcessLookupError:
                        exited = True
                        break
                    time.sleep(0.01)
                self.assertTrue(exited, f"watcher pid {wpid} did not exit cleanly")
                self.assertEqual(
                    checks_log.read_text().splitlines(),
                    [
                        "s0:disarmed_clean",
                        "s1:armed_0600",
                        "s2:symlink_rejected",
                        "s3:mode644_rejected",
                        "s4:owner_rejected",
                        "s29:mark1_done",
                        "s31:cooldown_suppressed",
                        "s32:mark2_done",
                        "s33:unplug_disarmed",
                    ],
                )
                # Note: step 29 mark reset ticks=0, so no spurious periodic at step 30!
                self.assertEqual(
                    events_log.read_text().splitlines(),
                    ["boot@1", "mark@29", "mark@32"],
                )
                self.assertEqual(
                    logger_log.read_text().splitlines(),
                    [
                        "-t|open-connect|diag_mark reason=mark",
                        "-t|open-connect|diag_mark reason=mark",
                    ],
                )
            finally:
                try:
                    os.kill(wpid, 9)
                except ProcessLookupError:
                    pass

    def test_diag_watcher_acc_off_preempts_diag_mark_req(self):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]
        hook_src = (ASSETS / "startup-hook.sh").read_text()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram = root / "ram"
            (ram / "ignition").mkdir(parents=True)
            ram.chmod(0o700)
            (ram / "boot-id").symlink_to("12345678-1234-1234-1234-123456789abc")
            mnt_sda1 = root / "mnt/sda1"
            mnt_sda1.mkdir(parents=True)
            (mnt_sda1 / "open-connect-log").write_text("")
            acc_val = root / "acc_value"
            acc_val.write_text("1\n")
            uptime = root / "uptime"
            uptime.write_text("100.00 50.00\n")
            tools = root / "tools"
            tools.mkdir(mode=0o700)
            logger_log = root / "logger.log"
            (tools / "stat").write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                "from pathlib import Path\n"
                "a = sys.argv[1:]\n"
                "fmt = a[0][2:] if a[0].startswith('-c') and a[0] != '-c' else a[1]\n"
                "st = Path(a[-1]).lstat()\n"
                "vals = {'a': format(st.st_mode & 0o777, 'o'), 'u': 0, 'g': 0}\n"
                "for k, v in vals.items(): fmt = fmt.replace('%' + k, str(v))\n"
                "print(fmt)\n"
            )
            (tools / "stat").chmod(0o700)
            (tools / "logger").write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                f"with open({str(logger_log)!r}, 'a') as f:\n"
                "    f.write('|'.join(sys.argv[1:]) + '\\n')\n"
            )
            (tools / "logger").chmod(0o700)

            events_log = root / "events.log"
            step_file = root / "step.count"
            step_file.write_text("0\n")
            pid_file = root / "watcher.pid"

            step_sleep = root / "step-sleep"
            step_sleep.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = 1 ]; then exit 0; fi\n'
                f"read -r s < {shlex.quote(str(step_file))}\n"
                "s=$((s + 1))\n"
                f'printf "%s\\n" "$s" > {shlex.quote(str(step_file))}\n'
                'if [ "$s" -eq 1 ]; then\n'
                f'  printf "0\\n" > {shlex.quote(str(acc_val))}\n'
                f'  printf "100000\\n" > {shlex.quote(str(ram / "diag-mark.req"))}\n'
                f"  chmod 600 {shlex.quote(str(ram / 'diag-mark.req'))}\n"
                'elif [ "$s" -ge 3 ]; then\n'
                f"  rm -f {shlex.quote(str(ram / 'boot-id'))}\n"
                "fi\n"
            )
            step_sleep.chmod(0o700)

            start = hook_src.index("oc_finish_selection() {")
            end = hook_src.index('\n        if test "$oc_result" = 95', start)
            fn_src = hook_src[start:end]
            fn_src = fn_src.replace(
                "PATH=/usr/bin:/bin:/usr/sbin:/sbin",
                f"PATH={shlex.quote(str(tools))}:/usr/bin:/bin:/usr/sbin:/sbin",
            )
            fn_src = fn_src.replace("/tmp/open-connect", str(ram))
            fn_src = fn_src.replace(
                "/tmp/mnt/$v/open-connect-log", f"{mnt_sda1.parent}/$v/open-connect-log"
            )
            fn_src = fn_src.replace("/sys/class/gpio/ACC_Sense/value", str(acc_val))
            fn_src = fn_src.replace("/proc/uptime", str(uptime))
            fn_src = fn_src.replace("sleep 2", f"{shlex.quote(str(step_sleep))} 2")
            fn_src = fn_src.replace("sleep 1", f"{shlex.quote(str(step_sleep))} 1")
            fn_src = fn_src.replace(
                "done\n                        ) </dev/null >/dev/null 2>&1 &",
                f"done\n                        ) </dev/null >/dev/null 2>&1 &\n"
                f"                        printf '%s\\n' \"$!\" > {shlex.quote(str(pid_file))}",
            )
            stub = (
                "oc_diag_run() {\n"
                f"  read -r s < {shlex.quote(str(step_file))}\n"
                f'  printf "%s@%s\\n" "$1" "$s" >> {shlex.quote(str(events_log))}\n'
                "  return 0\n"
                "}\n"
            )
            driver = root / "watch.sh"
            driver.write_text(stub + "oc_result=0\n" + fn_src + "\noc_finish_selection\n")
            res = subprocess.run([*shell, str(driver)], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr)
            wpid = int(pid_file.read_text().strip())
            try:
                deadline = time.monotonic() + 5.0
                exited = False
                while time.monotonic() < deadline:
                    try:
                        os.kill(wpid, 0)
                    except ProcessLookupError:
                        exited = True
                        break
                    time.sleep(0.01)
                self.assertTrue(exited, f"watcher pid {wpid} did not exit cleanly")
                self.assertEqual(events_log.read_text().splitlines(), ["boot@0", "acc_off@1"])
                self.assertFalse(logger_log.exists())
                # diag-mark.req was NOT consumed while acc=0.
                self.assertTrue((ram / "diag-mark.req").is_file())
            finally:
                try:
                    os.kill(wpid, 9)
                except ProcessLookupError:
                    pass

    def test_diag_watcher_uptime_edge_cases_and_bad_ram_dir(self):
        busybox = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")
        shell = [busybox, "sh"] if busybox else ["/bin/bash"]
        hook_src = (ASSETS / "startup-hook.sh").read_text()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram = root / "ram"
            (ram / "ignition").mkdir(parents=True)
            # Start with non-700 ram dir: watcher must refuse to touch diag-armed or diag-mark.req.
            ram.chmod(0o755)
            (ram / "boot-id").symlink_to("12345678-1234-1234-1234-123456789abc")
            mnt_sda1 = root / "mnt/sda1"
            mnt_sda1.mkdir(parents=True)
            sentinel = mnt_sda1 / "open-connect-log"
            sentinel.write_text("")
            acc_val = root / "acc_value"
            acc_val.write_text("1\n")
            uptime = root / "uptime"
            # Fresh boot (< 20 s) with octal-trap fractional digits .08.
            uptime.write_text("5.08 1.00\n")

            tools = root / "tools"
            tools.mkdir(mode=0o700)
            logger_log = root / "logger.log"
            (tools / "stat").write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                "from pathlib import Path\n"
                "a = sys.argv[1:]\n"
                "fmt = a[0][2:] if a[0].startswith('-c') and a[0] != '-c' else a[1]\n"
                "st = Path(a[-1]).lstat()\n"
                "vals = {'a': format(st.st_mode & 0o777, 'o'), 'u': 0, 'g': 0}\n"
                "for k, v in vals.items(): fmt = fmt.replace('%' + k, str(v))\n"
                "print(fmt)\n"
            )
            (tools / "stat").chmod(0o700)
            (tools / "logger").write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                f"with open({str(logger_log)!r}, 'a') as f:\n"
                "    f.write('|'.join(sys.argv[1:]) + '\\n')\n"
            )
            (tools / "logger").chmod(0o700)

            events_log = root / "events.log"
            checks_log = root / "checks.log"
            step_file = root / "step.count"
            step_file.write_text("0\n")
            pid_file = root / "watcher.pid"

            # Plant a pre-existing 0644 diag-armed + valid diag-mark.req while ram is 0755.
            (ram / "diag-armed").write_text("WRONG")
            (ram / "diag-armed").chmod(0o644)
            (ram / "diag-mark.req").write_text("5080\n")
            (ram / "diag-mark.req").chmod(0o600)

            step_sleep = root / "step-sleep"
            step_sleep.write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                "from pathlib import Path\n"
                f"ram = Path({str(ram)!r})\n"
                f"uptime = Path({str(uptime)!r})\n"
                f"checks = Path({str(checks_log)!r})\n"
                f"step_f = Path({str(step_file)!r})\n"
                "s = int(step_f.read_text().strip())\n"
                "armed = ram / 'diag-armed'\n"
                "req = ram / 'diag-mark.req'\n"
                "if s == 0:\n"
                "    # ram was 0755: neither diag-armed nor diag-mark.req may be touched.\n"
                "    assert armed.read_text() == 'WRONG'\n"
                "    assert (armed.lstat().st_mode & 0o777) == 0o644\n"
                "    assert req.is_file()\n"
                "    ram.chmod(0o700)\n"
                "    checks.open('a').write('s0:bad_dir_rejected\\n')\n"
                "elif s == 1:\n"
                "    # ram is now 0700: wrong-mode diag-armed was replaced with 0600, and 5.08 mark ran.\n"
                "    assert armed.read_text() == ''\n"
                "    assert (armed.lstat().st_mode & 0o777) == 0o600\n"
                "    assert not req.exists()\n"
                "    # Next request at 25.09 (octal-trap .09, delta 20.01 s >= 20 s) must run.\n"
                "    uptime.write_text('25.09 2.00\\n')\n"
                "    req.write_text('25090\\n')\n"
                "    req.chmod(0o600)\n"
                "    checks.open('a').write('s1:fresh_boot_5_08_ok\\n')\n"
                "elif s == 2:\n"
                "    assert not req.exists()\n"
                "    # Leading-zero integer '08.00' must fall back safely (not octal crash) to mark_cd=10.\n"
                "    uptime.write_text('08.00 2.00\\n')\n"
                "    req.write_text('8000\\n')\n"
                "    req.chmod(0o600)\n"
                "    checks.open('a').write('s2:octal_25_09_ok\\n')\n"
                "elif s == 3:\n"
                "    assert not req.exists()\n"
                "    # Unreadable/missing uptime while mark_cd > 0 must suppress rapid second mark.\n"
                "    uptime.unlink()\n"
                "    req.write_text('8001\\n')\n"
                "    req.chmod(0o600)\n"
                "    checks.open('a').write('s3:leading_zero_fallback_ok\\n')\n"
                "elif s == 4:\n"
                "    assert not req.exists()\n"
                "    checks.open('a').write('s4:unreadable_uptime_cd_suppressed\\n')\n"
                "    (ram / 'boot-id').unlink()\n"
                "step_f.write_text(f'{s + 1}\\n')\n"
            )
            step_sleep.chmod(0o700)

            start = hook_src.index("oc_finish_selection() {")
            end = hook_src.index('\n        if test "$oc_result" = 95', start)
            fn_src = hook_src[start:end]
            fn_src = fn_src.replace(
                "PATH=/usr/bin:/bin:/usr/sbin:/sbin",
                f"PATH={shlex.quote(str(tools))}:/usr/bin:/bin:/usr/sbin:/sbin",
            )
            fn_src = fn_src.replace("/tmp/open-connect", str(ram))
            fn_src = fn_src.replace(
                "/tmp/mnt/$v/open-connect-log", f"{mnt_sda1.parent}/$v/open-connect-log"
            )
            fn_src = fn_src.replace("/sys/class/gpio/ACC_Sense/value", str(acc_val))
            fn_src = fn_src.replace("/proc/uptime", str(uptime))
            fn_src = fn_src.replace("sleep 2", f"{shlex.quote(str(step_sleep))} 2")
            fn_src = fn_src.replace("sleep 1", f"{shlex.quote(str(step_sleep))} 1")
            fn_src = fn_src.replace(
                "done\n                        ) </dev/null >/dev/null 2>&1 &",
                f"done\n                        ) </dev/null >/dev/null 2>&1 &\n"
                f"                        printf '%s\\n' \"$!\" > {shlex.quote(str(pid_file))}",
            )
            stub = (
                "oc_diag_run() {\n"
                f"  read -r s < {shlex.quote(str(step_file))}\n"
                f'  printf "%s@%s\\n" "$1" "$s" >> {shlex.quote(str(events_log))}\n'
                "  return 0\n"
                "}\n"
            )
            driver = root / "watch.sh"
            driver.write_text(stub + "oc_result=0\n" + fn_src + "\noc_finish_selection\n")
            res = subprocess.run([*shell, str(driver)], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr)
            wpid = int(pid_file.read_text().strip())
            try:
                deadline = time.monotonic() + 5.0
                exited = False
                while time.monotonic() < deadline:
                    try:
                        os.kill(wpid, 0)
                    except ProcessLookupError:
                        exited = True
                        break
                    time.sleep(0.01)
                self.assertTrue(exited, f"watcher pid {wpid} did not exit cleanly")
                self.assertEqual(
                    checks_log.read_text().splitlines(),
                    [
                        "s0:bad_dir_rejected",
                        "s1:fresh_boot_5_08_ok",
                        "s2:octal_25_09_ok",
                        "s3:leading_zero_fallback_ok",
                        "s4:unreadable_uptime_cd_suppressed",
                    ],
                )
                self.assertEqual(
                    events_log.read_text().splitlines(),
                    ["boot@0", "mark@1", "mark@2", "mark@3"],
                )
            finally:
                try:
                    os.kill(wpid, 9)
                except ProcessLookupError:
                    pass


if __name__ == "__main__":
    unittest.main()
