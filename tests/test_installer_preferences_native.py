"""The shell and native selectors admit the same bounded preference data."""

import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_installer_preferences import ASSETS

ROOT = ASSETS.parents[1]


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class NativePreferences(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.binary = Path(cls.temp.name) / "boot-config"
        core_srcs = [
            ASSETS / "core" / name
            for name in (
                "oc-hash.c",
                "oc-io.c",
                "oc-manifest.c",
                "oc-record.c",
                "oc-config.c",
                "oc-guard.c",
                "oc-plan.c",
                "oc-store.c",
                "oc-boot.c",
            )
        ]
        subprocess.run(
            [
                "clang",
                "-DOC_HOST",
                "-D_GNU_SOURCE",
                "-std=c11",
                "-O2",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Wno-unused-function",
                "-I" + str(ASSETS),
                ROOT / "tests/fixtures/boot-config.c",
                *core_srcs,
                "-o",
                cls.binary,
            ],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.folder = Path(self.work.name)
        self.catalog = (ASSETS / "services.tsv").read_bytes()

    def fresh(self):
        rows = [
            line.split("|")
            for line in self.catalog.decode().splitlines()
            if line and not line.startswith("#")
        ]
        entries = {
            "aa-density": "0",
            "aa-touch": "0",
            "aa-wireless": "0",
            "base": "0",
            "carplay-autoshow": "0",
            "carplay-enhanced": "0",
            "carplay-hd": "0",
            "hold-scroll": "0",
            "menu-loop": "0",
            "metadata": "775:1000:1000",
            "nvram": "disable",
            "package": "a" * 64,
            "service-ids": ",".join(r[0] for r in rows),
            "source-order": "0",
            "touch": "1",
            "warning": "1",
            "wireless": "0",
        }
        for row in rows:
            entries[f"service.{row[0]}"] = row[2]
        return ("OC2\n" + "".join(f"{k}={entries[k]}\n" for k in sorted(entries))).encode()

    def decode(self, config, active=True):
        (self.folder / "services.tsv").write_bytes(self.catalog)
        (self.folder / "config").write_bytes(config)
        manifest = "".join(
            hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
            for p in sorted(self.folder.iterdir())
            if p.name != "files.sha256"
        )
        (self.folder / "files.sha256").write_text(manifest)
        return subprocess.run(
            [
                self.binary,
                self.folder,
                hashlib.sha256(manifest.encode()).hexdigest(),
                "active" if active else "stock",
            ],
            capture_output=True,
            timeout=3,
        ).returncode

    def test_canonical_and_catalog_growth_past_old_buffer_boundary(self):
        self.assertEqual(self.decode(self.fresh()), 0)
        self.assertEqual(self.decode(self.fresh().replace(b"touch=1", b"touch=2")), 0)
        self.assertEqual(self.decode(self.fresh().replace(b"touch=1", b"touch=3")), 0)
        self.assertNotEqual(self.decode(self.fresh().replace(b"touch=1", b"touch=4")), 0)
        for index in range(10):
            self.catalog += (
                f"z{index:02d}-long-service-name|Service|1|leaf{index}|Load.|Stop.\n".encode()
            )
        config = self.fresh()
        self.assertGreater(len(config), 256)
        self.assertLess(len(config), 1024)
        self.assertEqual(self.decode(config), 0)
        self.assertNotEqual(
            self.decode(config.replace(b"service.z00-long-service-name=1\n", b"")), 0
        )

    def test_malformed_config_refuses_before_selection(self):
        config = self.fresh()
        for opt_k in (
            b"aa-density",
            b"aa-touch",
            b"aa-wireless",
            b"carplay-autoshow",
            b"carplay-enhanced",
            b"carplay-hd",
        ):
            self.assertEqual(self.decode(config.replace(opt_k + b"=0", opt_k + b"=1")), 0)
            self.assertEqual(self.decode(config.replace(opt_k + b"=0\n", b"")), 0)
        self.assertEqual(self.decode(config.replace(b"aa-density=0", b"aa-density=2")), 0)
        for changed in (
            config.replace(b"aa-density=0", b"aa-density=3"),
            config.replace(b"aa-density=0", b"aa-density=120"),
            config.replace(b"aa-density=0", b"aa-density=01"),
            config.replace(b"aa-density=0", b"aa-density=0\naa-density=1"),
            config.replace(b"aa-density=0\naa-touch=0\n", b"aa-touch=0\naa-density=0\n"),
            config.replace(b"aa-touch=0", b"aa-touch=2"),
            config.replace(b"aa-touch=0", b"aa-touch=01"),
            config.replace(b"aa-touch=0", b"aa-touch=0\naa-touch=1"),
            config.replace(b"aa-wireless=0", b"aa-wireless=2"),
            config.replace(b"aa-wireless=0", b"aa-wireless=01"),
            config.replace(b"aa-wireless=0", b"aa-wireless=0\naa-wireless=1"),
            config.replace(b"carplay-autoshow=0", b"carplay-autoshow=2"),
            config.replace(b"carplay-autoshow=0", b"carplay-autoshow=01"),
            config.replace(b"carplay-autoshow=0", b"carplay-autoshow=0\ncarplay-autoshow=1"),
            config.replace(b"carplay-enhanced=0", b"carplay-enhanced=2"),
            config.replace(b"carplay-enhanced=0", b"carplay-enhanced=01"),
            config.replace(b"carplay-enhanced=0", b"carplay-enhanced=0\ncarplay-enhanced=1"),
            config.replace(b"carplay-hd=0", b"carplay-hd=2"),
            config.replace(b"carplay-hd=0", b"carplay-hd=01"),
            config.replace(b"carplay-hd=0", b"carplay-hd=0\ncarplay-hd=1"),
            config.replace(b"service-ids=android-auto,pandora,siriusxm", b"service-ids=pandora"),
            config.replace(
                b"service-ids=android-auto,pandora,siriusxm",
                b"service-ids=android-auto,android-auto,pandora",
            ),
            config.replace(
                b"service-ids=android-auto,pandora,siriusxm",
                b"service-ids=pandora,android-auto",
            ),
            config.replace(b"service-ids=android-auto,pandora,siriusxm\n", b""),
            config[:-1],
            config + b"\n",
            config.replace(b"base=0\n", b"base=0\nbase=0\n"),
            config.replace(b"base=0", b"base=00"),
            config.replace(b"base=0", b"base=0\0"),
            config.replace(b"metadata=775:1000:1000", b"metadata=00001:0:0"),
            config.replace(b"metadata=775:1000:1000", b"metadata=775:4294967296:0"),
            config.replace(b"service.pandora=1", b"service.unknown=1"),
            config.replace(b"wireless=0", b"wireless=2"),
            config + b"z=" + b"0" * 1024 + b"\n",
        ):
            with self.subTest(config=changed[:80]):
                self.assertNotEqual(self.decode(changed), 0)

    def test_decoder_consumes_the_authenticated_key_set_without_catalog_io(self):
        config = self.fresh()
        self.catalog = b"catalog validation belongs to maintenance, not the native decoder"
        self.assertEqual(self.decode(config), 0)

    def test_legacy_dvd_keys_remain_selectable_with_their_own_authenticated_list(self):
        for dvd in (0, 1):
            config = (
                self.fresh()
                .replace(
                    b"service-ids=android-auto,pandora,siriusxm",
                    b"service-ids=android-auto,dvd,pandora,siriusxm",
                )
                .replace(b"service.pandora=1", f"service.dvd={dvd}\nservice.pandora=1".encode())
            )
            self.assertEqual(self.decode(config), 0)
            self.assertEqual(self.decode(config.replace(b"carplay-autoshow=0\n", b"")), 0)
            self.assertNotEqual(self.decode(config.replace(b",dvd,", b",")), 0)
            self.assertNotEqual(self.decode(config.replace(b"service.dvd=", b"service.other=")), 0)

    def test_stock5_baseline_admitted_and_legacy_dev9_active_refused(self):
        self.assertEqual(self.decode(b"-|0|0|absent|755:0:0\n", False), 0)
        legacy = b"a" * 64 + b"|1|1|disable|755:0:0|0|1|1\n"
        self.assertNotEqual(self.decode(legacy, True), 0)
        self.assertNotEqual(self.decode(legacy, False), 0)
        for changed in (b"-|0|0|absent|755:0:0|1|0|0\n", b"-|2|0|absent|755:0:0\n"):
            self.assertNotEqual(self.decode(changed, False), 0)
        for fields in (5, 6, 7):
            self.assertNotEqual(
                self.decode(b"|".join(legacy.strip().split(b"|")[:fields]) + b"\n"), 0
            )
