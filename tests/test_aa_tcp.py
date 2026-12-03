"""Check the Wireless AA aap_service TCP_QUICKACK LD_PRELOAD interposer ELF contract and host behavior."""

import os
import re
import shutil
import signal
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


class AATcpInterposer(unittest.TestCase):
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
        shim = folder / "aa-tcp.so"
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
        self.assertNotIn(".rel.dyn", report)
        self.assertNotIn("(RUNPATH)", report)
        self.assertIn("Library rpath: [/usr/lib:/lib]", report)
        self.assertEqual(
            re.findall(r"Shared library: \[([^\]]+)\]", report),
            ["libdl.so.2", "libc.so.6"],
        )
        exports = set(
            re.findall(r"FUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+(\S+)", report),
        )
        self.assertEqual(exports, {"recv"})
        # Guard exact UND imports so compiler changes cannot silently emit libc/libgcc calls.
        undefs = set(
            re.findall(r"\S+\s+(?:GLOBAL|WEAK)\s+DEFAULT\s+UND\s+(\S+)", report),
        )
        self.assertEqual(undefs, {"dlsym"})
        version = (ROOT / "cmu/installer/VERSION").read_text().strip()
        packaged = folder / f"usb/open-connect-{version}-usb/open-connect"
        self.assertEqual((packaged / "aa-tcp.so").read_bytes(), shim.read_bytes())
        wrap = packaged / "aap-service-wrap.sh"
        self.assertEqual(
            wrap.read_bytes(), (ROOT / "cmu/installer/aap-service-wrap.sh").read_bytes()
        )
        self.assertIn(
            'LD_PRELOAD=/tmp/open-connect/feature/aa-tcp.so exec /usr/bin/aap_service "$@"',
            wrap.read_text(),
        )
        for stub in ("libdl.so.2", "libc.so.6"):
            self.assertFalse((packaged / stub).exists())

    def _sanitizer_flags(self, sanitizer):
        if sanitizer == "asan":
            flags = ["-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
            if sys.platform == "darwin":
                flags.append("-fno-omit-frame-pointer")
            return flags
        if sanitizer == "tsan":
            return ["-O1", "-g", "-fsanitize=thread"]
        return ["-O2"]

    def _build_host_fixture(self, program, sanitizer="asan"):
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
                *self._sanitizer_flags(sanitizer),
                ROOT / "tests/fixtures/aa-tcp.c",
                *export,
                "-o",
                program,
            ],
            check=True,
        )

    def _build_host_shim(self, shim, sanitizer="asan"):
        extra = ["-Wl,-undefined,dynamic_lookup"] if sys.platform == "darwin" else []
        subprocess.run(
            [
                "clang",
                "-shared",
                "-fPIC",
                "-Wall",
                "-Wextra",
                "-Werror",
                *self._sanitizer_flags(sanitizer),
                "-Ddlsym=aa_tcp_lookup",
                "-DOC_AA_TCP_HOST_TEST",
                ROOT / "cmu/features/aa/tcp.c",
                *extra,
                "-o",
                shim,
            ],
            check=True,
        )

    @unittest.skipUnless(shutil.which("clang"), "Clang required")
    def test_host_behavioral_asan_ubsan(self):
        shim = self.folder / "aa-tcp-asan.so"
        program = self.folder / "fixture-asan"
        self._build_host_shim(shim, sanitizer="asan")
        self._build_host_fixture(program, sanitizer="asan")
        for mode, marker in (
            ("basic", "aa-tcp basic passed"),
            ("concurrent", "aa-tcp concurrent passed"),
        ):
            with self.subTest(mode=mode):
                res = subprocess.run(
                    [program, shim, mode],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertIn(marker, res.stdout)

    @unittest.skipUnless(shutil.which("clang"), "Clang required")
    def test_host_concurrent_tsan(self):
        shim = self.folder / "aa-tcp-tsan.so"
        program = self.folder / "fixture-tsan"
        self._build_host_shim(shim, sanitizer="tsan")
        self._build_host_fixture(program, sanitizer="tsan")
        for mode, marker in (
            ("basic", "aa-tcp basic passed"),
            ("concurrent", "aa-tcp concurrent passed"),
        ):
            with self.subTest(mode=mode):
                res = subprocess.run(
                    [program, shim, mode],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertIn(marker, res.stdout)

    @unittest.skipUnless(shutil.which("clang"), "Clang required")
    def test_host_missing_recv_lookup_traps(self):
        shim = self.folder / "aa-tcp-plain.so"
        program = self.folder / "fixture-plain"
        self._build_host_shim(shim, sanitizer=None)
        self._build_host_fixture(program, sanitizer=None)
        res = subprocess.run(
            [program, shim, "missing"],
            capture_output=True,
            timeout=10,
        )
        # Clang emits brk on AArch64 and an illegal instruction on x86/ARM32.
        trap = signal.SIGTRAP if os.uname().machine in ("arm64", "aarch64") else signal.SIGILL
        self.assertEqual(res.returncode, -trap)


if __name__ == "__main__":
    unittest.main()
