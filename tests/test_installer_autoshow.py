"""Exercise page-owned autoshow without devices or extracted firmware."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "cmu/installer"
CI17 = ROOT / "runs/loading-ux-20261124/ci-ad10c3a/extracted/open-connect"


@unittest.skipUnless(shutil.which("node"), "Node.js required")
class CarPlayAutoshow(unittest.TestCase):
    def test_connection_and_owner_lifecycles(self):
        subprocess.run(
            ["node", ROOT / "tests/fixtures/carplay.js", ROOT / "cmu/installer"],
            check=True,
            timeout=15,
        )

    @unittest.skipUnless(CI17.is_dir(), "private archived CI17 bundle required")
    def test_archived_browser_handoff(self):
        stock = ROOT / "runs/wave-c-20261123/firmware/jci/gui/framework/js/Websockets.js"
        if not stock.is_file():
            self.skipTest("private exact-v74 Websockets required")
        phone = ROOT / "runs/issue132-loading-ux/rootfs/jci/gui/apps/phone/js/phoneApp.js"
        subprocess.run(
            ["node", ROOT / "tests/fixtures/carplay.js", ASSETS, stock, CI17]
            + ([phone] if phone.is_file() else []),
            check=True,
            timeout=15,
        )


class PageBudgets(unittest.TestCase):
    def test_each_authored_inode_fits_its_allocated_pages(self):
        caps = {
            "carplay.js": 8192,
            "settings.js": 65536,
            "runtime.js": 32768,
            "maintenance.js": 32768,
            "dialog.js": 16384,
            "loader.js": 8192,
            "system-hook.js": 15872,
            "service.sh": 24576,
            "wireless.sh": 16384,
            "usb-service.sh": 8192,
            "run.sh": 8192,
            "session.sh": 16384,
            "startup-hook.sh": 16384,
            "carplayd-wrap.sh": 4096,
            "nng-speed.sh": 4096,
            "preferences.awk": 8192,
            "ui-profile.awk": 8192,
            "sm-profile.awk": 16384,
            "ui-modules.tsv": 12288,
        }
        pkg_sh = (ROOT / "tooling/package-usb.sh").read_text()
        pkg_line = next(
            ln for ln in pkg_sh.splitlines() if ln.startswith("for limit in dialog.js:")
        )
        pkg_caps = dict(
            (item.split(":", 1)[0], int(item.split(":", 1)[1]))
            for item in pkg_line.removeprefix("for limit in ").removesuffix("; do").split()
        )
        self.assertEqual(caps, pkg_caps)
        for name, cap in caps.items():
            with self.subTest(name=name):
                self.assertLessEqual((ASSETS / name).stat().st_size, cap)


@unittest.skipUnless(
    CI17.is_dir() and shutil.which("clang"), "private archived CI17 bundle and Clang required"
)
class ArchivedMaintenance(unittest.TestCase):
    def test_upgrade_defaults_and_old_writer_refusal(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "config"

            def write(package, data=None):
                catalog = package / "services.tsv"
                args = [
                    "awk",
                    "-v",
                    "operation=write",
                    "-v",
                    "catalog=" + str(catalog),
                    "-v",
                    "catalog_bytes=" + str(catalog.stat().st_size),
                    "-v",
                    "package_id=" + "a" * 64,
                    "-v",
                    "metadata_value=755:0:0",
                    "-v",
                    "nvram_value=disable",
                ]
                if data is not None:
                    config.write_bytes(data)
                    args += ["-v", "input=" + str(config), "-v", "input_bytes=" + str(len(data))]
                return subprocess.run(
                    [*args, "-f", package / "preferences.awk"], capture_output=True, timeout=5
                )

            old = write(CI17)
            self.assertEqual(old.returncode, 0, old.stderr)
            refused_new = write(ASSETS, old.stdout)
            self.assertNotEqual(refused_new.returncode, 0)
            self.assertEqual(refused_new.stdout, b"")
            upgraded = old.stdout.replace(b"base=0\n", b"base=0\ncarplay-autoshow=0\n", 1)
            refused_old = write(CI17, upgraded)
            self.assertNotEqual(refused_old.returncode, 0)
            self.assertEqual(refused_old.stdout, b"")
