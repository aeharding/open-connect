"""Check the CarPlay touch LD_PRELOAD interposer ELF contract and multi-threaded behavior."""

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READELF = shutil.which("llvm-readelf") or next(
    (
        p
        for p in ("/opt/homebrew/opt/llvm/bin/llvm-readelf", "/usr/bin/readelf")
        if Path(p).exists()
    ),
    None,
)
LLD = shutil.which("ld.lld") or next(
    (p for p in ("/opt/homebrew/opt/lld/bin/ld.lld",) if Path(p).exists()),
    None,
)


class CarPlayTouchInterposer(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(READELF and LLD, "LLVM tools required")
    def test_release_elf_layout_and_zero_relcount(self):
        subprocess.run(
            ["make", "release", "OUT=" + str(self.folder / "build")],
            cwd=ROOT,
            check=True,
            capture_output=True,
            timeout=45,
        )
        folder = self.folder / "build"
        shim = folder / "carplay-touch.so"
        report = subprocess.check_output(
            [READELF, "-l", "-S", "-d", "-r", "--dyn-syms", shim],
            text=True,
        )
        loads = re.findall(r"^\s+LOAD\s+.*$", report, re.M)
        self.assertEqual(len(loads), 2)
        self.assertRegex(loads[0], r"R E 0x1000$")
        self.assertRegex(loads[1], r"RW  0x1000$")
        self.assertIn("BIND_NOW", report)
        self.assertNotIn("GNU_RELRO", report)
        # Mazda v74 glibc 2.13 skips rel.plt[0] when DT_RELCOUNT > 0 is combined with BIND_NOW.
        self.assertNotIn("RELCOUNT", report)
        self.assertNotIn("R_ARM_RELATIVE", report)
        self.assertNotIn(".init_array", report)
        self.assertEqual(
            re.findall(r"Shared library: \[([^\]]+)\]", report),
            ["libCoreUtils.so", "libAirPlay.so", "libdl.so.2", "libpthread.so.0"],
        )
        exports = set(
            re.findall(r"FUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+(\S+)", report),
        )
        self.assertEqual(
            exports,
            {
                "HIDDeviceSetProperty",
                "HIDDeregisterDevice",
                "AirPlayReceiverSessionSetDelegate",
                "AirPlayReceiverSessionSendCommand",
                "HIDDevicePostReport",
            },
        )
        # Guard exact UND imports so compiler changes cannot silently emit libc/libgcc calls.
        undefs = set(
            re.findall(r"\S+\s+(?:GLOBAL|WEAK)\s+DEFAULT\s+UND\s+(\S+)", report),
        )
        self.assertEqual(
            undefs,
            {
                "CFGetTypeID",
                "CFDataGetTypeID",
                "CFDataGetBytePtr",
                "CFDataGetLength",
                "dlsym",
                "pthread_mutex_init",
                "pthread_mutex_lock",
                "pthread_mutex_unlock",
                "pthread_cond_init",
                "pthread_cond_wait",
                "pthread_cond_signal",
                "pthread_create",
                "pthread_detach",
                "pthread_self",
                "pthread_equal",
            },
        )
        version = (ROOT / "cmu/installer/VERSION").read_text().strip()
        packaged = folder / f"usb/open-connect-{version}-usb/open-connect"
        self.assertEqual((packaged / "carplay-touch.so").read_bytes(), shim.read_bytes())
        for stub in ("libCoreUtils.so", "libAirPlay.so", "libdl.so.2", "libpthread.so.0"):
            self.assertFalse((packaged / stub).exists())

    def _run_host_scenario(self, mode="all", extra_defines=()):
        shim = self.folder / "carplay-touch.so"
        program = self.folder / "fixture"
        diag_path = self.folder / "touch-cp.diag"
        diag_tmp = self.folder / "touch-cp.diag.tmp"
        extra = ["-Wl,-undefined,dynamic_lookup"] if sys.platform == "darwin" else []
        subprocess.run(
            [
                "clang",
                "-shared",
                "-fPIC",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Ddlsym=cp_lookup",
                "-DOC_CARPLAY_TOUCH_HOST_TEST",
                f'-DOC_TOUCH_DIAG_PATH="{diag_path}"',
                f'-DOC_TOUCH_DIAG_TMP_PATH="{diag_tmp}"',
                *extra_defines,
                ROOT / "cmu/features/carplay/touch.c",
                *extra,
                "-o",
                shim,
            ],
            check=True,
        )
        export = (
            ["-Wl,-export_dynamic", "-lpthread"]
            if sys.platform == "darwin"
            else ["-rdynamic", "-ldl", "-lpthread"]
        )
        subprocess.run(
            [
                "clang",
                "-Wall",
                "-Wextra",
                "-Werror",
                ROOT / "tests/fixtures/carplay-touch.c",
                *export,
                "-o",
                program,
            ],
            check=True,
        )
        res = subprocess.run(
            [program, shim, diag_path, diag_tmp, mode],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(diag_path.is_file(), "touch-cp.diag should be written by flusher_main")
        self.assertFalse(diag_tmp.exists())
        text = diag_path.read_text()
        self.assertLess(len(text.encode()), 512)
        diag_kv = dict(tok.split("=", 1) for tok in text.strip().split())
        return res.stdout, diag_kv

    def test_host_behavioral_coalescing_mt_conversion_autoflush_and_reconnect(self):
        stdout, diag_kv = self._run_host_scenario("all")
        self.assertIn("all 11 groups passed", stdout)
        self.assertEqual(int(diag_kv["in"]), 0)
        self.assertEqual(int(diag_kv["max_in"]), 19)
        self.assertEqual(int(diag_kv["serr"]), 1)
        self.assertEqual(int(diag_kv["derr"]), 2)
        self.assertGreater(int(diag_kv["calls"]), 0)
        self.assertEqual(int(diag_kv["sent"]), 35)
        self.assertGreater(int(diag_kv["coal"]), 0)
        self.assertGreater(int(diag_kv["flush"]), 0)
        self.assertGreater(int(diag_kv["down"]), 0)
        self.assertGreater(int(diag_kv["up"]), 0)
        done = int(diag_kv["done"])
        rtt_cnt = int(diag_kv["rtt_cnt"])
        self.assertEqual(done, 31)
        self.assertEqual(rtt_cnt, 31)
        buckets = sum(int(diag_kv[k]) for k in ("b10", "b25", "b50", "b100", "b250", "b250p"))
        self.assertEqual(buckets, rtt_cnt)
        self.assertLess(int(diag_kv["rtt_max"]), 10000)
        self.assertLess(int(diag_kv["rtt_last"]), 10000)
        self.assertLess(int(diag_kv["gap_max"]), 10000)
        for key in ("rtt_sum", "gap50", "ts_ms"):
            self.assertIn(key, diag_kv)
        self.assertGreater(int(diag_kv["ts_ms"]), 0)

    def test_move_only_gap_ignores_tap_hold_and_post_lock_blocking(self):
        stdout, diag_kv = self._run_host_scenario("move_gap")
        self.assertIn("move_gap passed", stdout)
        self.assertEqual(int(diag_kv["up"]), 5)
        self.assertEqual(int(diag_kv["gap50"]), 1)
        self.assertGreaterEqual(int(diag_kv["gap_max"]), 65)

    def test_inflight_over_64_preserves_done_cnt_and_rtt_tail_buckets(self):
        stdout, diag_kv = self._run_host_scenario("overflow_done")
        self.assertIn("overflow_done passed", stdout)
        self.assertEqual(int(diag_kv["in"]), 0)
        self.assertEqual(int(diag_kv["max_in"]), 69)
        self.assertEqual(int(diag_kv["sent"]), 74)
        self.assertEqual(int(diag_kv["derr"]), 1)
        self.assertEqual(int(diag_kv["done"]), 73)
        self.assertEqual(int(diag_kv["rtt_cnt"]), 68)
        buckets = sum(int(diag_kv[k]) for k in ("b10", "b25", "b50", "b100", "b250", "b250p"))
        self.assertEqual(buckets, int(diag_kv["rtt_cnt"]))
        self.assertGreaterEqual(int(diag_kv["b250"]), 1)
        self.assertGreaterEqual(int(diag_kv["b250p"]), 1)

    def test_live_stall_freshness_and_up_debounce(self):
        stdout, diag_kv = self._run_host_scenario("live_stall")
        self.assertIn("live_stall passed", stdout)
        self.assertEqual(int(diag_kv["in"]), 0)
        self.assertEqual(int(diag_kv["up"]), 5)
        self.assertGreaterEqual(int(diag_kv["coal"]), 2)
        self.assertGreater(int(diag_kv["ts_ms"]), 0)

    def test_sustained_drag_periodic_refresh_and_flush_priority(self):
        stdout, diag_kv = self._run_host_scenario(
            "sustained_drag",
            extra_defines=("-DOC_TOUCH_DIAG_PERIOD_MS=200", "-DOC_TOUCH_DIAG_STALL_MS=5000"),
        )
        self.assertIn("sustained_drag passed", stdout)
        self.assertEqual(int(diag_kv["in"]), 0)
        self.assertEqual(int(diag_kv["flush"]), 2)
        self.assertEqual(int(diag_kv["up"]), 1)
        self.assertGreater(int(diag_kv["ts_ms"]), 0)


if __name__ == "__main__":
    unittest.main()
