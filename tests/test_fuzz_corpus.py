"""Deterministic ASan + UBSan corpus replay for all C parser libFuzzer targets.

Compiles each `tests/fuzz/fuzz_*.c` target together with `tests/fuzz/replay_main.c`
using plain `clang -fsanitize=address,undefined` (no libFuzzer runtime needed)
and replays every checked-in seed/regression file under `tests/fuzz/corpus/<target>/`
plus synthetic boundary inputs (empty, 1-byte, all-0x00, all-0xFF).

To run a live libFuzzer campaign locally with Homebrew LLVM:
    /opt/homebrew/opt/llvm/bin/clang -g -O1 -fsanitize=fuzzer,address,undefined \\
        -fno-sanitize-recover=all -DOC_CARPLAY_IAP_IDLE_HOST_TEST \\
        tests/fuzz/fuzz_carplay_iap_elf.c -o /tmp/fuzz_carplay_iap_elf
    /tmp/fuzz_carplay_iap_elf tests/fuzz/corpus/fuzz_carplay_iap_elf -max_total_time=60
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from tests.host_bins import ROOT, _build_cached, _cache_dir

FUZZ_DIR = ROOT / "tests/fuzz"
CORPUS_DIR = FUZZ_DIR / "corpus"
REPLAY_MAIN = FUZZ_DIR / "replay_main.c"
INSTALLER_CORE = ROOT / "cmu/installer/core"
MAX_CORPUS_BYTES = 200 * 1024

COMMON_FLAGS = (
    "-O1",
    "-fsanitize=address,undefined",
    "-fno-sanitize-recover=all",
    "-fno-omit-frame-pointer",
    "-Wall",
    "-Wextra",
    "-Werror",
)

EDGE_CASES: tuple[tuple[str, bytes], ...] = (
    ("edge-empty", b""),
    ("edge-1b-zero", b"\x00"),
    ("edge-1b-one", b"\x01"),
    ("edge-1b-nl", b"\n"),
    ("edge-1b-ff", b"\xff"),
    ("edge-64b-zero", b"\x00" * 64),
    ("edge-64b-ff", b"\xff" * 64),
    ("edge-4096b-ff", b"\xff" * 4096),
)


@dataclass(frozen=True)
class FuzzTarget:
    name: str
    sources: tuple[Path, ...]
    extra_deps: tuple[Path, ...]
    flags: tuple[str, ...]


TARGETS: tuple[FuzzTarget, ...] = (
    FuzzTarget(
        name="fuzz_installer_parsers",
        sources=(
            REPLAY_MAIN,
            FUZZ_DIR / "fuzz_installer_parsers.c",
            FUZZ_DIR / "fuzz_installer_http.c",
            INSTALLER_CORE / "oc-hash.c",
            INSTALLER_CORE / "oc-io.c",
            INSTALLER_CORE / "oc-manifest.c",
            INSTALLER_CORE / "oc-config.c",
            INSTALLER_CORE / "oc-guard.c",
            INSTALLER_CORE / "oc-root.c",
            INSTALLER_CORE / "oc-access.c",
            INSTALLER_CORE / "oc-txn.c",
            INSTALLER_CORE / "oc-render.c",
        ),
        extra_deps=(
            INSTALLER_CORE / "oc-core.h",
            INSTALLER_CORE / "oc-record.c",
            INSTALLER_CORE / "oc-plan.c",
            INSTALLER_CORE / "oc-aa-ctl.c",
            ROOT / "cmu/installer/api.c",
        ),
        flags=("-DOC_HOST",),
    ),
    FuzzTarget(
        name="fuzz_carplay_iap_elf",
        sources=(
            REPLAY_MAIN,
            FUZZ_DIR / "fuzz_carplay_iap_elf.c",
        ),
        extra_deps=(ROOT / "cmu/features/carplay/iap-idle.c",),
        flags=("-DOC_CARPLAY_IAP_IDLE_HOST_TEST",),
    ),
    FuzzTarget(
        name="fuzz_aa_hud_proto",
        sources=(
            REPLAY_MAIN,
            FUZZ_DIR / "fuzz_aa_hud_proto.c",
        ),
        extra_deps=(
            ROOT / "cmu/features/aa/hud.c",
            ROOT / "cmu/features/aa/aa-internal.h",
            ROOT / "cmu/features/hud/vbs-hud.h",
        ),
        flags=("-DOC_AA_HUD_HOST_TEST", "-pthread"),
    ),
    FuzzTarget(
        name="fuzz_carplay_hud_bplist",
        sources=(
            REPLAY_MAIN,
            FUZZ_DIR / "fuzz_carplay_hud_bplist.c",
        ),
        extra_deps=(
            ROOT / "cmu/features/carplay/hud.c",
            ROOT / "cmu/features/hud/vbs-hud.h",
        ),
        flags=("-DOC_CARPLAY_HUD_HOST_TEST", "-pthread"),
    ),
    FuzzTarget(
        name="fuzz_aa_wireless_proto",
        sources=(
            REPLAY_MAIN,
            FUZZ_DIR / "fuzz_aa_wireless_proto.c",
        ),
        extra_deps=(
            ROOT / "cmu/features/aa/wireless.c",
            ROOT / "cmu/features/aa/aa-internal.h",
        ),
        flags=("-DOC_AA_WIRELESS_HOST_TEST", "-pthread"),
    ),
)


def _compile_target(target: FuzzTarget) -> Path:
    return _build_cached(
        f"replay-{target.name}",
        list(target.sources),
        [*COMMON_FLAGS, *target.flags],
        extra_deps=target.extra_deps,
    )


@unittest.skipUnless(shutil.which("clang"), "clang required for ASan/UBSan corpus replay")
class FuzzCorpusReplayTests(unittest.TestCase):
    _bins: dict[str, Path] = {}
    _edge_tmp: tempfile.TemporaryDirectory[str] | None = None
    _edge_files: list[Path] = []

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        _cache_dir()
        with ThreadPoolExecutor(max_workers=len(TARGETS)) as pool:
            futures = {target.name: pool.submit(_compile_target, target) for target in TARGETS}
            cls._bins = {name: fut.result() for name, fut in futures.items()}
        cls._edge_tmp = tempfile.TemporaryDirectory(prefix="oc-fuzz-edges-")
        edge_dir = Path(cls._edge_tmp.name)
        cls._edge_files = []
        for name, payload in EDGE_CASES:
            path = edge_dir / name
            path.write_bytes(payload)
            cls._edge_files.append(path)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._edge_tmp is not None:
            cls._edge_tmp.cleanup()
            cls._edge_tmp = None
        super().tearDownClass()

    def _replay_target(self, name: str) -> None:
        corpus_dir = CORPUS_DIR / name
        self.assertTrue(corpus_dir.is_dir(), f"missing corpus directory: {corpus_dir}")
        corpus_files = sorted(p for p in corpus_dir.iterdir() if p.is_file())
        self.assertGreater(len(corpus_files), 0, f"empty corpus directory: {corpus_dir}")

        binary = self._bins[name]
        env = dict(os.environ)
        env["ASAN_OPTIONS"] = "halt_on_error=1:abort_on_error=0"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"

        inputs = [*(str(p) for p in corpus_files), *(str(p) for p in self._edge_files)]
        result = subprocess.run(
            [str(binary), *inputs],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"{name} ASan/UBSan replay failed ({len(inputs)} inputs, exit {result.returncode}):\n"
            f"{result.stdout}{result.stderr}",
        )

    def test_corpus_directories_and_footprint(self) -> None:
        total_bytes = 0
        for target in TARGETS:
            corpus_dir = CORPUS_DIR / target.name
            self.assertTrue(corpus_dir.is_dir(), f"missing corpus dir: {corpus_dir}")
            files = [p for p in corpus_dir.iterdir() if p.is_file()]
            self.assertGreater(len(files), 0, f"empty corpus dir: {corpus_dir}")
            total_bytes += sum(p.stat().st_size for p in files)
        self.assertLessEqual(
            total_bytes,
            MAX_CORPUS_BYTES,
            f"checked-in fuzz corpus too large: {total_bytes} bytes > {MAX_CORPUS_BYTES}",
        )
        self.assertTrue(
            (CORPUS_DIR / "fuzz_carplay_iap_elf/regression-relro-overflow").is_file(),
            "missing RELRO overflow regression seed",
        )

    def test_replay_installer_parsers(self) -> None:
        self._replay_target("fuzz_installer_parsers")

    def test_replay_carplay_iap_elf(self) -> None:
        self._replay_target("fuzz_carplay_iap_elf")

    def test_replay_aa_hud_proto(self) -> None:
        self._replay_target("fuzz_aa_hud_proto")

    def test_replay_carplay_hud_bplist(self) -> None:
        self._replay_target("fuzz_carplay_hud_bplist")

    def test_replay_aa_wireless_proto(self) -> None:
        self._replay_target("fuzz_aa_wireless_proto")


if __name__ == "__main__":
    unittest.main()
