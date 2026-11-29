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


class CarPlayTouchInterposer(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(READELF and shutil.which("ld.lld"), "LLVM tools required")
    def test_release_elf_layout_zero_relcount_and_package_budget(self):
        subprocess.run(
            ["make", "release", "OUT=" + str(self.folder / "build")],
            cwd=ROOT,
            check=True,
            capture_output=True,
            timeout=45,
        )
        folder = self.folder / "build"
        shim = folder / "carplay-touch.so"
        self.assertLessEqual(shim.stat().st_size, 16384)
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
        # Packaging must reject an oversized carplay-touch.so even when make skips linking.
        shim.write_bytes(b"x" * 16385)
        result = subprocess.run(
            ["sh", "tooling/package-usb.sh", folder],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("carplay-touch.so exceeds its RAM page budget", result.stderr)

    def test_host_behavioral_coalescing_mt_conversion_autoflush_and_reconnect(self):
        shim = self.folder / "carplay-touch.so"
        program = self.folder / "fixture"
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
        res = subprocess.run([program, shim], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("all 10 groups passed", res.stdout)


if __name__ == "__main__":
    unittest.main()
