"""Exercise the real native api HTTP parser, firmware guard, index renderer, and record invariants."""

import hashlib
import itertools
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.host_bins import copy_host_api, host_api

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "cmu/installer"
TOKEN = "a" * 32


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class InstallerApi(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.api = self.root / "api"
        self.token = self.root / "token"
        self.token.write_text(TOKEN + "\n")
        copy_host_api(self.api)

    def request(self, body=None, headers=None):
        body = body or (TOKEN + "|-|status|session|-|-").encode()
        headers = headers or (
            b"POST /control HTTP/1.1\r\nHost: 127.0.0.1:39883\r\nContent-Type: text/plain;charset=UTF-8\r\n"
            + f"Content-Length: {len(body)}\r\n\r\n".encode()
        )
        return headers + body

    def invoke(self, request):
        return subprocess.run(
            [self.api, self.token],
            input=request,
            capture_output=True,
            timeout=5,
            env={**os.environ, "OC_HOST_ROOT": str(self.root)},
        )

    def test_session_liveness_is_authenticated_and_returns_cors_headers(self):
        for closed in (False, True):
            if closed:
                (self.root / "closed").touch()
            result = self.invoke(self.request((TOKEN + "|-|status|session|-|-").encode()))
            self.assertEqual(result.returncode, 0, result.stderr)
            headers, body = result.stdout.split(b"\r\n\r\n", 1)
            self.assertIn(b"Access-Control-Allow-Origin: *", headers)
            self.assertEqual(json.loads(body), {"ok": True, "closed": closed})
        result = self.invoke(self.request(("f" * 32 + "|-|status|session|-|-").encode()))
        self.assertIn(b"403 Forbidden", result.stdout)

    def media_fixture(self):
        registry = self.root / "registry"
        sessions = registry / "sessions"
        installed, usb = (sessions / n for n in ("session-ABC123", "session-xyz789"))
        installed.mkdir(parents=True)
        usb.mkdir()
        self.token = installed / "token"
        self.token.write_text(TOKEN + "\n")
        (registry / "runtime").symlink_to(installed)
        (registry / "usb-runtime").symlink_to(usb)
        usb_token = "b" * 32
        (usb / "token").write_text(usb_token + "\n")
        offer = f"{usb.name}|{usb_token}\n"
        return registry, usb, offer

    def media(self):
        result = self.invoke(self.request((TOKEN + "|-|status|media|-|-").encode()))
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.split(b"\r\n\r\n", 1)[1])

    def test_media_discovery_requires_a_final_offer_and_installed_role(self):
        registry, usb, offer = self.media_fixture()
        self.assertEqual(self.media(), {"ok": True, "media": None})
        (usb / "offer").write_text(offer)
        self.assertEqual(
            self.media(),
            {"ok": True, "media": {"session": usb.name, "token": "b" * 32}},
        )
        (usb / "closed").touch()
        self.assertEqual(self.media(), {"ok": True, "media": None})
        (usb / "closed").unlink()
        installed_token = self.token
        self.token = usb / "token"
        request = self.request(("b" * 32 + "|-|status|media|-|-").encode())
        result = self.invoke(request)
        self.assertEqual(json.loads(result.stdout.split(b"\r\n\r\n", 1)[1])["media"], None)
        self.token = installed_token
        (registry / "runtime").unlink()
        self.assertEqual(self.media(), {"ok": True, "media": None})

    def test_media_discovery_rejects_malformed_or_unmatched_pairs(self):
        registry, usb, offer = self.media_fixture()
        for data in (
            offer.rstrip(),
            offer + "x",
            offer.replace("b", "c"),
            "session-OTHER1|" + "b" * 32 + "\n",
        ):
            with self.subTest(data=data):
                (usb / "offer").write_text(data)
                self.assertEqual(self.media(), {"ok": True, "media": None})
        (usb / "offer").unlink()
        (self.root / "offer").write_text(offer)
        (usb / "offer").symlink_to(self.root / "offer")
        self.assertEqual(self.media(), {"ok": True, "media": None})
        (usb / "offer").unlink()
        (usb / "offer").write_text(offer)
        (registry / "usb-runtime").unlink()
        (registry / "usb-runtime").symlink_to(self.root)
        self.assertEqual(self.media(), {"ok": True, "media": None})

    def test_media_discovery_discards_a_pointer_replaced_during_read(self):
        registry, usb, offer = self.media_fixture()
        successor = usb.parent / "session-NEW123"
        successor.mkdir()
        os.mkfifo(usb / "offer")
        failures = []

        def replace_while_reading():
            until = time.monotonic() + 3
            try:
                while True:
                    try:
                        fd = os.open(usb / "offer", os.O_WRONLY | os.O_NONBLOCK)
                        break
                    except OSError:
                        if time.monotonic() >= until:
                            raise
                        time.sleep(0.005)
                with os.fdopen(fd, "w") as writer:
                    (registry / "usb-runtime").unlink()
                    (registry / "usb-runtime").symlink_to(successor)
                    writer.write(offer)
            except Exception as error:
                failures.append(error)

        writer = threading.Thread(target=replace_while_reading)
        writer.start()
        try:
            self.assertEqual(self.media(), {"ok": True, "media": None})
        finally:
            writer.join(timeout=4)
        self.assertFalse(writer.is_alive())
        self.assertEqual(failures, [])

    def test_bad_framing_and_commands_never_dispatch(self):
        valid = self.request()
        cases = [
            *(
                self.request((TOKEN + "|-|set|" + key + "|" + pair).encode())
                for key in (
                    "warning",
                    "base",
                    "wireless",
                    "pandora",
                    "uart",
                    "ssh",
                    "carplay-autoshow",
                )
                for pair in ("0|2", "2|1")
            ),
            self.request((TOKEN + "|-|set|touch|2|4").encode()),
            self.request((TOKEN + "|-|set|touch|4|1").encode()),
            self.request((TOKEN + "|-|set|aa-density|0|3").encode()),
            self.request((TOKEN + "|-|set|aa-density|3|0").encode()),
            self.request((TOKEN + "|-|set|aa-density|0|120").encode()),
            self.request((TOKEN + "|-|set|prefer-wireless|0|3").encode()),
            self.request((TOKEN + "|-|restart|settings|-|-").encode()),
            self.request((TOKEN + "|-|status|settings|0|-").encode()),
            self.request((TOKEN + "|-|status|unknown|-|-").encode()),
            valid.replace(b"POST", b"GET", 1),
            valid.replace(b"/control", b"/anything", 1),
            valid.replace(b"Host:", b"Content-Length: 47\r\nHost:", 1),
            valid.replace(b"Host:", b"Transfer-Encoding: chunked\r\nHost:", 1),
            valid.replace(b"Host:", b"Expect: 100-continue\r\nHost:", 1),
            valid.replace(b"text/plain;charset=UTF-8", b"application/json"),
            valid + b"x",
            valid.replace(b"status", b"reboot"),
            self.request((TOKEN + "|-|undo|-|-|-").encode()),
            self.request((TOKEN + "|-|uninstall|confirm|-|-").encode()),
            self.request((TOKEN + "|-|export|-|-|-").encode()),
            self.request((TOKEN + "|-|export|other|-|-").encode()),
            self.request((TOKEN + "|-|export|diag|0|-").encode()),
            self.request((TOKEN + "|-|import|other|-|-").encode()),
            self.request((TOKEN + "|-|import|diag|-|-").encode()),
            valid.replace(b"status", b"sta\x00us"),
            self.request((TOKEN + "|-|status|-|-|-|extra").encode()),
            self.request((TOKEN + "|-|set|" + "a" * 33 + "|0|1").encode()),
            self.request((TOKEN + "|-|set|-bad|0|1").encode()),
            self.request((TOKEN + "|-|set|pandora|1|2").encode()),
            self.request((TOKEN + "|-|set|base|0|2").encode()),
            self.request((TOKEN + "|-|set|wireless|0|2").encode()),
            b"POST /control HTTP/1.1\r\n" + b"x" * 4100,
        ]
        for request in cases:
            with self.subTest(request=request[:70]):
                result = self.invoke(request)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(b'"closed"', result.stdout)

    def test_wrong_or_symlinked_token_never_dispatches(self):
        result = self.invoke(self.request().replace(TOKEN.encode(), b"b" * 32))
        self.assertIn(b"403 Forbidden", result.stdout)
        self.token.rename(self.root / "real-token")
        self.token.symlink_to(self.root / "real-token")
        result = self.invoke(self.request())
        self.assertIn(b"403 Forbidden", result.stdout)
        self.assertNotIn(b'"closed"', result.stdout)

    def test_partial_reads(self):
        with subprocess.Popen(
            [self.api, self.token], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as process:
            request = self.request()
            for offset in range(0, len(request), 7):
                process.stdin.write(request[offset : offset + 7])
                process.stdin.flush()
            process.stdin.close()
            response = process.stdout.read()
            self.assertEqual(process.wait(timeout=5), 0)
            self.assertEqual(
                json.loads(response.split(b"\r\n\r\n", 1)[1]), {"ok": True, "closed": False}
            )

    def test_export_diag_passes_http_framing(self):
        result = self.invoke(self.request((TOKEN + "|-|export|diag|-|-").encode()))
        self.assertIn(b"200 OK", result.stdout)
        self.assertNotIn(b"bad_request", result.stdout)

    def test_aa_density_set_passes_http_framing(self):
        for pair in ("0|1", "1|2", "2|0"):
            with self.subTest(pair=pair):
                result = self.invoke(self.request((TOKEN + "|-|set|aa-density|" + pair).encode()))
                self.assertIn(b"200 OK", result.stdout)
                self.assertNotIn(b"bad_request", result.stdout)


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class InstallerApiNative(unittest.TestCase):
    """Exercise native C oc_firmware_guard, oc_render_index_native, and record/fingerprint invariants."""

    def test_native_firmware_guard_and_completion_exemption(self):
        api = host_api()
        boot_id = "12345678-1234-1234-1234-123456789abc"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram = root / "tmp/open-connect"
            data = root / "tmp/mnt/data_persist/open-connect"
            sess = ram / "sessions/session-fg0001"
            for d in (
                ram,
                sess,
                data,
                data / "packages",
                data / "snapshots",
                root / "proc/self",
                root / "jci/gui/framework/js",
                root / "jci/lvds",
                root / "jci/scripts",
                root / "dev",
            ):
                d.mkdir(parents=True, exist_ok=True)
            for d in (ram, sess, data, data / "packages", data / "snapshots"):
                d.chmod(0o700)
            (root / "dev/urandom").write_bytes(os.urandom(256))
            (ram / "lock").write_bytes(b"")
            (ram / "lock").chmod(0o600)
            (ram / "boot-id").symlink_to(boot_id)
            (ram / "runtime").symlink_to(sess)
            (sess / "token").write_text(TOKEN + "\n")
            (sess / "token").chmod(0o600)

            pkg_dir = data / "packages/.new-pkg"
            pkg_dir.mkdir(mode=0o700)
            for name in ("VERSION", "services.tsv"):
                shutil.copyfile(ASSETS / name, pkg_dir / name)
                (pkg_dir / name).chmod(0o600)
            pkg_mf = "".join(
                hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                for p in sorted(pkg_dir.iterdir())
            )
            (pkg_dir / "files.sha256").write_text(pkg_mf)
            pkg_id = hashlib.sha256(pkg_mf.encode()).hexdigest()
            pkg = data / "packages" / pkg_id
            pkg_dir.rename(pkg)
            shutil.copyfile(pkg / "files.sha256", sess / "files.sha256")
            shutil.copyfile(pkg / "VERSION", sess / "VERSION")

            snap_dir = data / "snapshots/.new-snap"
            snap_dir.mkdir(mode=0o700)
            cfg = (
                f"OC2\nbase=0\ncarplay-autoshow=0\nmetadata=755:{os.getuid()}:{os.getgid()}\n"
                f"nvram=disable\npackage={pkg_id}\nservice-ids=android-auto,pandora,siriusxm\n"
                "service.android-auto=1\nservice.pandora=1\nservice.siriusxm=1\n"
                "touch=1\nwarning=1\nwireless=0\n"
            )
            (snap_dir / "config").write_text(cfg)
            (snap_dir / "config").chmod(0o600)
            snap_mf = "".join(
                hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                for p in sorted(snap_dir.iterdir())
            )
            (snap_dir / "files.sha256").write_text(snap_mf)
            snap_id = hashlib.sha256(snap_mf.encode()).hexdigest()
            snap = data / "snapshots" / snap_id
            snap_dir.rename(snap)
            (ram / "selected").write_text(snap_id + "\n")
            (ram / "selected").chmod(0o600)
            (data / "record").write_text(
                f"OC1|active|{'1' * 32}|{pkg_id}|{snap_id}|{snap_id}|-|-|-|3|-|{boot_id}|installed\n"
            )
            (data / "record").chmod(0o600)

            ver = root / "jci/version.ini"
            ver.write_text(
                "[VersionInfo]\n"
                'JCI_SW_VER="MAZ_CMU-150_74.00.324"\n'
                'JCI_SW_VER_PATCH="A"\n'
                'JCI_SW_FLAVOR="cmu150_NA"\n'
                + "".join(f'JCI_BLM_MOD_{i:03d}="BLM_MOD_{i:03d}_01.00.000"\n' for i in range(400))
            )
            mounts = root / "proc/self/mounts"
            mounts_ro = (
                "rootfs / rootfs rw 0 0\n"
                "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
                "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
            )
            mounts.write_text(mounts_ro)
            fw = root / "jci/gui/framework/js/GuiFramework.js"
            lvds = root / "jci/lvds/lvds_service"
            board = root / "jci/scripts/get_board_type.sh"
            fw.write_bytes(b"synthetic framework\n")
            lvds.write_bytes(b"synthetic lvds\n")
            board.write_text("#!/bin/sh\nexit 1\n")
            board.chmod(0o700)
            pins = root / "pins.txt"
            pins.write_text(
                f"root/framework.js={hashlib.sha256(fw.read_bytes()).hexdigest()}\n"
                f"root/lvds-service={hashlib.sha256(lvds.read_bytes()).hexdigest()}\n"
                f"root/board.sh={hashlib.sha256(board.read_bytes()).hexdigest()}\n"
            )

            base_env = {
                **os.environ,
                "OC_HOST_ROOT": str(root),
                "OC_HOST_NONROOT": "1",
                "OC_HOST_PINS": str(pins),
            }

            def req(rev, op, arg, exp="-", des="-", env_override=None):
                body = f"{TOKEN}|{rev}|{op}|{arg}|{exp}|{des}".encode()
                raw = (
                    b"POST /control HTTP/1.1\r\nHost: 127.0.0.1:15555\r\n"
                    b"Content-Type: text/plain;charset=UTF-8\r\n"
                    + f"Content-Length: {len(body)}\r\n\r\n".encode()
                    + body
                )
                env = {**base_env, **(env_override or {})}
                if (
                    env_override
                    and "OC_HOST_NONROOT" in env_override
                    and env_override["OC_HOST_NONROOT"] is None
                ):
                    env.pop("OC_HOST_NONROOT", None)
                proc = subprocess.run(
                    [str(api), str(sess / "token")],
                    input=raw,
                    env=env,
                    capture_output=True,
                    timeout=10,
                )
                _, payload = proc.stdout.split(b"\r\n\r\n", 1)
                return proc.returncode, json.loads(payload)

            rc, ans = req("-", "status", "settings")
            self.assertEqual(rc, 0, ans)
            self.assertTrue(ans["ok"])
            self.assertFalse(ans["wirelessFactory"])
            rc, comp = req("-", "status", "completion")
            self.assertEqual(rc, 0, comp)
            self.assertTrue(comp["completionReady"])

            if os.getuid() != 0:
                rc, ans = req("-", "status", "settings", env_override={"OC_HOST_NONROOT": None})
                self.assertNotEqual(rc, 0)
                self.assertEqual(ans["error"], "root_required")

            fw_bytes, lvds_bytes = fw.read_bytes(), lvds.read_bytes()
            fw.unlink()
            lvds.unlink()
            rc, comp = req("-", "status", "completion")
            self.assertEqual(rc, 0, comp)
            self.assertTrue(comp["completionReady"])
            for call_args in (
                ("-", "status", "settings", "-", "-"),
                (snap_id, "dismiss", "-", "-", "-"),
                (snap_id, "set", "warning", "1", "0"),
            ):
                rc, err = req(*call_args)
                self.assertNotEqual(rc, 0)
                self.assertEqual(err["error"], "unsupported_framework")
            fw.write_bytes(fw_bytes)
            rc, err = req("-", "status", "settings")
            self.assertEqual(err["error"], "unsupported_display")
            lvds.write_bytes(lvds_bytes)

            mounts.write_text(mounts_ro.replace("ro,noatime", "rw,noatime"))
            rc, ans = req("-", "status", "settings")
            self.assertEqual(rc, 0, ans)
            rc, err = req(snap_id, "set", "warning", "1", "0")
            self.assertEqual(err["error"], "root_mount_changed")

            mounts.write_text(mounts_ro.replace("rw,noatime", "ro,noatime"))
            _, err = req("-", "status", "completion")
            self.assertEqual(err["error"], "persistence_unavailable")
            mounts.write_text(mounts_ro.replace("ro,noatime", "rw"))
            _, err = req("-", "status", "completion")
            self.assertEqual(err["error"], "invalid_boot_mounts")
            mounts.write_text(mounts_ro)
            ver_bytes = ver.read_bytes()
            ver.write_text('JCI_SW_VER="wrong"\n')
            _, err = req("-", "status", "completion")
            self.assertEqual(err["error"], "unsupported_firmware")
            ver.write_bytes(ver_bytes)

            # dismiss|- clears notice to "-" without poisoning the live Settings session with closed.
            rc, dis = req(snap_id, "dismiss", "-")
            self.assertEqual(rc, 0, dis)
            self.assertEqual(dis, {"ok": True})
            self.assertFalse((sess / "closed").exists())
            rc, sess_st = req("-", "status", "session")
            self.assertEqual(rc, 0, sess_st)
            self.assertEqual(sess_st, {"ok": True, "closed": False})
            rc, comp2 = req("-", "status", "completion")
            self.assertEqual(rc, 0, comp2)
            self.assertEqual(comp2["notice"], "-")
            self.assertFalse(comp2["completionReady"])

            # World/group-readable ram/lock is rejected as invalid_lock.
            (ram / "lock").chmod(0o644)
            rc, lerr = req("-", "status", "settings")
            self.assertNotEqual(rc, 0)
            self.assertEqual(lerr["error"], "invalid_lock")
            (ram / "lock").chmod(0o600)

            # Empty state dir (crashed uninstall cleanup): USB status|settings sets pending+restart,
            # and OP_INSTALL refuses with operation_pending instead of forking install.
            for child in list(data.iterdir()):
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            (ram / "runtime").unlink()
            (ram / "usb-runtime").symlink_to(sess)
            rc, ust = req("-", "status", "settings")
            self.assertEqual(rc, 0, ust)
            self.assertTrue(ust["pending"])
            self.assertTrue(ust["restart"])
            rc, ierr = req("-", "install", "-")
            self.assertNotEqual(rc, 0)
            self.assertEqual(ierr["error"], "operation_pending")

    def test_native_index_html_matrix_64_combos(self):
        """Exercise oc_render_index_native in oc-render.c across all 64 (w, b, a, aa, pa, sx) combos."""
        idx_tpl = (
            '<html><head><script src="common/js/logDefaults.js"></script></head>\n'
            "<body><script>/*@TOKEN@*/framework.init();</script></body></html>\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            harness = tdir / "idx_harness.c"
            harness.write_text(
                '#include "oc-core.h"\n'
                "#include <stdlib.h>\n"
                "int main(int argc, char **argv) {\n"
                "  if (argc != 9) return 64;\n"
                "  int pdir = (int)oc_openat(OC_CWD, argv[1], OC_DIRECTORY, 0);\n"
                "  int cdir = (int)oc_openat(OC_CWD, argv[2], OC_DIRECTORY, 0);\n"
                "  int wdir = (int)oc_openat(OC_CWD, argv[3], OC_DIRECTORY, 0);\n"
                "  char pmf_buf[4096], cmf_buf[4096]; OcManifest pmf, cmf;\n"
                '  if (oc_text(pdir, "files.sha256", pmf_buf, sizeof pmf_buf, 0) <= 0 || !oc_manifest(pmf_buf, &pmf, 0)) return 2;\n'
                '  if (oc_text(cdir, "files.sha256", cmf_buf, sizeof cmf_buf, 0) <= 0 || !oc_manifest(cmf_buf, &cmf, 0)) return 3;\n'
                "  OcPrefs p = {0};\n"
                '  p.touch = getenv("OC_TOUCH");\n'
                '  if (!p.touch) p.touch = "1";\n'
                "  p.warning = argv[4]; p.base = argv[5]; p.autoshow = argv[6];\n"
                '  p.source_order = getenv("OC_SO");\n'
                '  p.menu_loop = getenv("OC_ML");\n'
                '  p.hold_scroll = getenv("OC_HS");\n'
                '  p.svc_ids[0] = "android-auto"; p.svc_vals[0] = argv[7];\n'
                '  p.svc_ids[1] = "pandora"; p.svc_vals[1] = argv[8];\n'
                '  p.svc_ids[2] = "siriusxm"; p.svc_vals[2] = getenv("OC_SXM");\n'
                "  p.svc_count = 3;\n"
                "  return oc_render_index_native(pdir, &pmf, cdir, &cmf, wdir, &p, OC_REGION_NA) ? 0 : 1;\n"
                "}\n"
            )
            core = ROOT / "cmu/installer/core"
            bin_path = tdir / "idx_harness"
            subprocess.run(
                [
                    "clang",
                    "-DOC_HOST",
                    "-I",
                    str(core),
                    "-fsanitize=address,undefined",
                    str(harness),
                    str(core / "oc-hash.c"),
                    str(core / "oc-io.c"),
                    str(core / "oc-manifest.c"),
                    str(core / "oc-record.c"),
                    str(core / "oc-config.c"),
                    str(core / "oc-guard.c"),
                    str(core / "oc-root.c"),
                    str(core / "oc-access.c"),
                    str(core / "oc-txn.c"),
                    str(core / "oc-render.c"),
                    "-o",
                    str(bin_path),
                ],
                check=True,
            )
            pdir, cdir = tdir / "pkg", tdir / "comp"
            pdir.mkdir(mode=0o700)
            cdir.mkdir(mode=0o700)
            for nm in ("system-hook.js", "base-logging.js"):
                shutil.copyfile(ASSETS / nm, pdir / nm)
            (pdir / "files.sha256").write_text(
                "".join(
                    hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                    for p in sorted(pdir.iterdir())
                )
            )
            for nm in ("index-on.html", "index-off.html"):
                (cdir / nm).write_text(idx_tpl)
            (cdir / "files.sha256").write_text(
                "".join(
                    hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                    for p in sorted(cdir.iterdir())
                )
            )
            base_log_text = (ASSETS / "base-logging.js").read_text().strip()
            for w, b, a, aa, pa, sx in itertools.product("01", repeat=6):
                wdir = tdir / f"w_{w}{b}{a}{aa}{pa}{sx}"
                wdir.mkdir(mode=0o700)
                c_res = subprocess.run(
                    [str(bin_path), str(pdir), str(cdir), str(wdir), w, b, a, aa, pa],
                    env={**os.environ, "OC_SXM": sx},
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(c_res.returncode, 0, (w, b, a, aa, pa, sx, c_res.stderr))
                rendered = (wdir / "index.html").read_text()
                self.assertEqual(base_log_text in rendered, b == "1")
                self.assertEqual("feature/carplay.js" in rendered, a == "1")
                hidden = []
                if b == "1":
                    hidden += ["stitcher", "dab", "tv", "aharadio", "dvd"]
                if pa == "0":
                    hidden.append("pandora")
                if sx == "0":
                    hidden += ["satradio", "xmaudio", "xmdata"]
                if b == "1" and aa == "0":
                    hidden.append("androidauto")
                if w == "1" or hidden:
                    self.assertIn(f'[{w},"{",".join(hidden)}"]', rendered)
                else:
                    self.assertNotIn("OPEN_CONNECT_APPLIED", rendered)
                    self.assertNotIn("framework, [", rendered)
                # Build-time marker comments must NEVER leak into rendered index.html.
                for marker in (
                    "OPEN_CONNECT_AA_CALL",
                    "OPEN_CONNECT_SO_CALL",
                    "OPEN_CONNECT_NAV_CALL",
                    "OPEN_CONNECT_SPEED_CALL",
                    "OPEN_CONNECT_AA_BEGIN",
                    "OPEN_CONNECT_AA_END",
                    "OPEN_CONNECT_SO_BEGIN",
                    "OPEN_CONNECT_SO_END",
                    "OPEN_CONNECT_NAV_BEGIN",
                    "OPEN_CONNECT_NAV_END",
                    "OPEN_CONNECT_SPEED_BEGIN",
                    "OPEN_CONNECT_SPEED_END",
                ):
                    self.assertNotIn(marker, rendered)
                self.assertNotIn("unlockSpeed", rendered)

            # Verify touch=3 injects unlockSpeed cleanly even when warning=0/base=0/no hidden apps,
            # and leaves zero leaked markers in all combinations.
            for w, so, ml, hs in (
                ("0", "0", "0", "0"),
                ("1", "0", "0", "0"),
                ("0", "1", "0", "0"),
                ("0", "0", "1", "1"),
                ("1", "1", "1", "1"),
            ):
                wdir = tdir / f"sp_{w}{so}{ml}{hs}"
                wdir.mkdir(mode=0o700)
                c_res = subprocess.run(
                    [str(bin_path), str(pdir), str(cdir), str(wdir), w, "0", "0", "1", "1"],
                    env={
                        **os.environ,
                        "OC_TOUCH": "3",
                        "OC_SXM": "1",
                        "OC_SO": so,
                        "OC_ML": ml,
                        "OC_HS": hs,
                    },
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(c_res.returncode, 0, (w, so, ml, hs, c_res.stderr))
                rendered = (wdir / "index.html").read_text()
                self.assertIn("function unlockSpeed()", rendered)
                self.assertIn("if (applied[5]) { unlockSpeed(); }", rendered)
                self.assertIn(f'[{w},"",{so},{ml},{hs},1]', rendered)
                for marker in (
                    "OPEN_CONNECT_SPEED_BEGIN",
                    "OPEN_CONNECT_SPEED_END",
                    "OPEN_CONNECT_SPEED_CALL",
                    "OPEN_CONNECT_APPLIED",
                ):
                    self.assertNotIn(marker, rendered)

            # Verify source-order, menu-loop, and hold-scroll render cleanly with zero leaked markers.
            for so, ml, hs in (
                ("1", "0", "0"),
                ("0", "1", "0"),
                ("0", "0", "1"),
                ("1", "1", "1"),
            ):
                wdir = tdir / f"nav_{so}{ml}{hs}"
                wdir.mkdir(mode=0o700)
                c_res = subprocess.run(
                    [str(bin_path), str(pdir), str(cdir), str(wdir), "0", "1", "0", "0", "1"],
                    env={**os.environ, "OC_SXM": "1", "OC_SO": so, "OC_ML": ml, "OC_HS": hs},
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(c_res.returncode, 0, (so, ml, hs, c_res.stderr))
                rendered = (wdir / "index.html").read_text()
                for marker in (
                    "OPEN_CONNECT_AA_CALL",
                    "OPEN_CONNECT_SO_CALL",
                    "OPEN_CONNECT_NAV_CALL",
                ):
                    self.assertNotIn(marker, rendered)
                self.assertEqual("reorderSources(app);" in rendered, so == "1")
                self.assertEqual("installNav();" in rendered, ml == "1" or hs == "1")
                if ml == "1" or hs == "1":
                    self.assertIn(f",{so},{ml},{hs}]", rendered)
                else:
                    self.assertIn(",1]", rendered)

            # carplay-autoshow=1 alone (nd==0) must reject missing or duplicated framework.init().
            for label, bad_tpl in (
                (
                    "missing_init",
                    '<html><head><script src="common/js/logDefaults.js"></script></head>\n'
                    "<body><script>/*@TOKEN@*/</script></body></html>\n",
                ),
                (
                    "dup_init",
                    '<html><head><script src="common/js/logDefaults.js"></script></head>\n'
                    "<body><script>/*@TOKEN@*/framework.init();\nframework.init();</script></body></html>\n",
                ),
            ):
                bcdir = tdir / f"comp_{label}"
                bcdir.mkdir(mode=0o700)
                for nm in ("index-on.html", "index-off.html"):
                    (bcdir / nm).write_text(bad_tpl)
                (bcdir / "files.sha256").write_text(
                    "".join(
                        hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                        for p in sorted(bcdir.iterdir())
                    )
                )
                wdir = tdir / f"w_{label}"
                wdir.mkdir(mode=0o700)
                c_res = subprocess.run(
                    [str(bin_path), str(pdir), str(bcdir), str(wdir), "0", "0", "1", "1", "1"],
                    env={**os.environ, "OC_SXM": "1"},
                    capture_output=True,
                    timeout=5,
                )
                self.assertNotEqual(c_res.returncode, 0, f"expected refusal for {label}")

    def test_record_apply_phase_invariants_fail_closed_and_key_fingerprint(self):
        """Cover OC1|apply recovery, phase/before/after invariants, dismiss:usb symlink refusal,
        and OC_HOST_SSH_KEYGEN fingerprint bounds."""
        api_bin = host_api()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram = root / "tmp/open-connect"
            data = root / "tmp/mnt/data_persist/open-connect"
            sess = ram / "sessions/session-apinv1"
            for d in (ram, sess, data / "packages", data / "snapshots", data / "keys"):
                d.mkdir(parents=True, mode=0o700)
            for d in (ram, ram / "sessions", sess, data):
                d.chmod(0o700)
            (ram / "lock").write_bytes(b"")
            (ram / "lock").chmod(0o600)
            (ram / "runtime").symlink_to(sess)

            pkg_dir = data / "packages/.pkg"
            pkg_dir.mkdir(mode=0o700)
            for name in ("VERSION", "services.tsv"):
                shutil.copyfile(ASSETS / name, pkg_dir / name)
                (pkg_dir / name).chmod(0o600)
            pmf = "".join(
                hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                for p in sorted(pkg_dir.iterdir())
            )
            (pkg_dir / "files.sha256").write_text(pmf)
            pkg_id = hashlib.sha256(pmf.encode()).hexdigest()
            pkg_dir.rename(data / "packages" / pkg_id)
            shutil.copyfile(data / "packages" / pkg_id / "VERSION", sess / "VERSION")

            snap_work = data / "snapshots/.snap"
            snap_work.mkdir(mode=0o700)
            cfg = (
                f"OC2\nbase=0\ncarplay-autoshow=0\nmetadata=755:{os.getuid()}:{os.getgid()}\n"
                f"nvram=absent\npackage={pkg_id}\nservice-ids=android-auto,pandora,siriusxm\n"
                "service.android-auto=1\nservice.pandora=1\nservice.siriusxm=1\n"
                "touch=0\nwarning=0\nwireless=0\n"
            )
            (snap_work / "config").write_text(cfg)
            (snap_work / "config").chmod(0o600)
            smf = f"{hashlib.sha256(cfg.encode()).hexdigest()}  config\n"
            (snap_work / "files.sha256").write_text(smf)
            (snap_work / "files.sha256").chmod(0o600)
            cur_snap = hashlib.sha256(smf.encode()).hexdigest()
            snap_work.rename(data / "snapshots" / cur_snap)

            base_fields = [
                "OC1",
                "active",
                "1" * 32,
                pkg_id,
                cur_snap,
                cur_snap,
                "-",
                "-",
                "-",
                "3",
                "-",
                "-",
                "-",
            ]
            orig_rec_bytes = ("|".join(base_fields) + "\n").encode()
            (data / "record").write_bytes(orig_rec_bytes)
            (data / "record").chmod(0o600)
            (ram / "selected").write_text(cur_snap + "\n")
            (ram / "selected").chmod(0o600)

            base_env = {
                **os.environ,
                "OC_HOST_ROOT": str(root),
                "OC_HOST_NONROOT": "1",
                "OC_HOST_SKIP_FW_GUARD": "1",
                "OC_HOST_WIRELESS_FILE": str(root / "no-wireless"),
            }

            def run_cli(args, *, extra_env=None):
                env = {**base_env, **(extra_env or {})}
                proc = subprocess.run(
                    [str(api_bin), *args], capture_output=True, text=True, timeout=10, env=env
                )
                return proc, json.loads(proc.stdout)

            # 1) Valid OC1|apply pending record succeeds on both Settings and USB status:settings.
            apply_fields = list(base_fields)
            apply_fields[1] = "apply"
            apply_fields[6] = cur_snap
            apply_fields[7] = cur_snap
            (data / "record").write_text("|".join(apply_fields) + "\n")
            proc, st = run_cli(["--handle", str(sess), "-", "status", "settings", "-", "-"])
            self.assertEqual(proc.returncode, 0, (st, proc.stderr))
            self.assertTrue(st["ok"] and st["pending"])
            self.assertEqual(st["revision"], apply_fields[2])
            (ram / "runtime").unlink()
            (ram / "usb-runtime").symlink_to(sess)
            proc, ust = run_cli(["--handle", str(sess), "-", "status", "settings", "-", "-"])
            self.assertEqual(proc.returncode, 0, (ust, proc.stderr))
            self.assertTrue(ust["ok"] and ust["pending"])
            self.assertEqual(ust["revision"], apply_fields[2])

            # 2) dismiss:usb with a symlinked session/closed file must fail closed.
            target = root / "symlink-closed-target"
            target.write_text("")
            (sess / "closed").symlink_to(target)
            proc, derr = run_cli(["--handle", str(sess), "-", "dismiss", "usb", "-", "-"])
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(derr["ok"])
            (sess / "closed").unlink()
            (ram / "usb-runtime").unlink()
            (ram / "runtime").symlink_to(sess)

            # 3) Malformed phase <-> (before, after) combinations rejected as invalid_record.
            for bad_phase, bad_before, bad_after in (
                ("active", cur_snap, cur_snap),
                ("purge", cur_snap, cur_snap),
                ("removed", cur_snap, "-"),
                ("set", "-", "-"),
                ("apply", "-", cur_snap),
                ("install", cur_snap, "-"),
            ):
                with self.subTest(phase=bad_phase, before=bad_before, after=bad_after):
                    bad = list(base_fields)
                    bad[1], bad[6], bad[7] = bad_phase, bad_before, bad_after
                    (data / "record").write_text("|".join(bad) + "\n")
                    proc, err = run_cli(
                        ["--handle", str(sess), "-", "status", "settings", "-", "-"]
                    )
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertEqual(err, {"ok": False, "error": "invalid_record"})
            (data / "record").write_bytes(orig_rec_bytes)

            # 4) oc_key_fingerprint via OC_HOST_SSH_KEYGEN: valid vs oversized (>=128 chars) rejected.
            key_bytes = b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKeyForOpenConnect test@host\n"
            key_id = hashlib.sha256(key_bytes).hexdigest()
            key_file = data / "keys" / f"{key_id}.cmu"
            key_file.write_bytes(key_bytes)
            key_file.chmod(0o600)
            snap_key = data / "snapshots/.new-keytest"
            shutil.copytree(data / "snapshots" / cur_snap, snap_key)
            (snap_key / "access").write_text(f"0|1|{key_id}|755:0:0|644:0:0|-\n")
            (snap_key / "access").chmod(0o600)
            (snap_key / "runlogin").write_text("rl\n")
            (snap_key / "runlogin").chmod(0o600)
            (snap_key / "sshd.conf").write_text("sc\n")
            (snap_key / "sshd.conf").chmod(0o600)
            (snap_key / "files.sha256").unlink()
            mf = "".join(
                hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                for p in sorted(snap_key.iterdir())
            )
            (snap_key / "files.sha256").write_text(mf)
            (snap_key / "files.sha256").chmod(0o600)
            key_snap_id = hashlib.sha256(mf.encode()).hexdigest()
            snap_key.rename(data / "snapshots" / key_snap_id)
            krec = list(base_fields)
            krec[5] = key_snap_id
            (data / "record").write_text("|".join(krec) + "\n")
            (ram / "selected").write_text(key_snap_id + "\n")

            fake_kg = root / "fake-ssh-keygen"
            fp_valid = "ab:cd:ef:01:23:45:67:89:ab:cd:ef:01:23:45:67:89"
            fake_kg.write_text(f'#!/bin/sh\nprintf "256 %s %s (ED25519)\\n" "{fp_valid}" "$3"\n')
            fake_kg.chmod(0o700)
            proc, kst = run_cli(
                ["--handle", str(sess), "-", "status", "settings", "-", "-"],
                extra_env={"OC_HOST_SSH_KEYGEN": str(fake_kg)},
            )
            self.assertEqual(proc.returncode, 0, (kst, proc.stderr))
            self.assertEqual(kst["fingerprint"], fp_valid)
            fp_long = "ab:" * 45 + "cd"
            fake_kg.write_text(f'#!/bin/sh\nprintf "256 %s %s (ED25519)\\n" "{fp_long}" "$3"\n')
            proc, kst2 = run_cli(
                ["--handle", str(sess), "-", "status", "settings", "-", "-"],
                extra_env={"OC_HOST_SSH_KEYGEN": str(fake_kg)},
            )
            self.assertEqual(proc.returncode, 0, (kst2, proc.stderr))
            self.assertEqual(kst2["fingerprint"], "-")

    def test_listener_startup_race_returns_busy_not_session_replaced_185(self):
        import fcntl

        api_bin = host_api()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve() / "race185"
            ram = root / "tmp/open-connect"
            sess = ram / "sessions/session-abc123"
            sess.mkdir(parents=True, mode=0o700)
            ram.chmod(0o700)
            (ram / "sessions").chmod(0o700)
            lock = ram / "lock"
            lock.touch(mode=0o600)
            env = {
                **os.environ,
                "OC_HOST_ROOT": str(root),
                "OC_HOST_NONROOT": "1",
                "OC_HOST_SKIP_FW_GUARD": "1",
            }

            def call():
                proc = subprocess.run(
                    [str(api_bin), "--handle", str(sess), "-", "status", "completion", "-", "-"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    env=env,
                )
                return proc, json.loads(proc.stdout)

            # 1) Lock exclusively held, no runtime symlink yet, session not closed -> transient "busy"
            with lock.open("r+b") as lf:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    proc, res = call()
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertEqual(res, {"ok": False, "error": "busy"})

                    # 2) Same lock held, but session explicitly closed -> terminal "session_replaced"
                    (sess / "closed").touch(mode=0o600)
                    proc, res = call()
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertEqual(res, {"ok": False, "error": "session_replaced"})
                    (sess / "closed").unlink()
                finally:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

            # 3) Lock released and still no pointer -> terminal "session_replaced"
            proc, res = call()
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(res, {"ok": False, "error": "session_replaced"})

    def test_oc_run_cmd_io_closed_stdio_and_fd_swap(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            src = d / "probe.c"
            exe = d / "probe"
            src.write_text(
                '#include "oc-core.h"\n'
                "#include <fcntl.h>\n"
                "#include <stdio.h>\n"
                "#include <string.h>\n"
                "#include <unistd.h>\n"
                "int main(int argc, char **argv) {\n"
                '    const char *mode = argc > 1 ? argv[1] : "";\n'
                "    char cap[64] = {0};\n"
                '    if (strcmp(mode, "pfd01") == 0) {\n'
                "        int fd = open(argv[2], O_RDONLY | O_CLOEXEC);\n"
                "        int hi = fcntl(fd, F_DUPFD_CLOEXEC, 10);\n"
                "        close(fd); close(0); close(1);\n"
                '        char *av[] = {"/bin/cat", 0};\n'
                '        int rc = oc_run_cmd_io("/bin/cat", av, hi, -1, cap, sizeof cap, -1);\n'
                '        return (rc == 0 && strcmp(cap, "hello\\n") == 0) ? 0 : 1;\n'
                "    }\n"
                '    if (strcmp(mode, "devnull0") == 0) {\n'
                "        close(0); close(1); close(2);\n"
                '        char *av[] = {"/bin/sh", "-c", "exec 3<&0 4>&1 5>&2", 0};\n'
                '        return oc_run_cmd_io("/bin/sh", av, -1, -1, 0, 0, -1) == 0 ? 0 : 1;\n'
                "    }\n"
                '    if (strcmp(mode, "pfd02") == 0) {\n'
                "        int fd = open(argv[2], O_RDONLY | O_CLOEXEC);\n"
                "        int hi = fcntl(fd, F_DUPFD_CLOEXEC, 10);\n"
                "        close(fd); close(0); close(2);\n"
                '        char *av[] = {"/bin/sh", "-c", "cat; exec 5>&2", 0};\n'
                '        int rc = oc_run_cmd_io("/bin/sh", av, hi, -1, cap, sizeof cap, -1);\n'
                '        return (rc == 0 && strcmp(cap, "hello\\n") == 0) ? 0 : 1;\n'
                "    }\n"
                '    if (strcmp(mode, "swap01") == 0) {\n'
                "        int in_f = open(argv[2], O_RDONLY | O_CLOEXEC);\n"
                "        int out_f = open(argv[3], O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);\n"
                "        dup2(out_f, 0); dup2(in_f, 1); close(in_f); close(out_f);\n"
                '        char *av[] = {"/bin/cat", 0};\n'
                '        return oc_run_cmd_io("/bin/cat", av, 1, 0, 0, 0, -1) == 0 ? 0 : 1;\n'
                "    }\n"
                "    return 2;\n"
                "}\n"
            )
            subprocess.run(
                [
                    "clang",
                    "-DOC_HOST",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    f"-I{ASSETS / 'core'}",
                    str(src),
                    str(ASSETS / "core/oc-io.c"),
                    str(ASSETS / "core/oc-hash.c"),
                    str(ASSETS / "core/oc-manifest.c"),
                    "-o",
                    str(exe),
                ],
                check=True,
                timeout=20,
            )
            inp = d / "in.txt"
            out = d / "out.txt"
            inp.write_text("hello\n")
            for mode in ("pfd01", "devnull0", "pfd02", "swap01"):
                with self.subTest(mode=mode):
                    r = subprocess.run([str(exe), mode, str(inp), str(out)], timeout=10)
                    self.assertEqual(r.returncode, 0)
            self.assertEqual(out.read_text(), "hello\n")

    def test_core_c_fail_closed_helpers(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            src = d / "probe.c"
            exe = d / "probe"
            nul_file = d / "has_nul.txt"
            nul_file.write_bytes(b"abc\x00def\n")
            src.write_text(
                '#include "oc-core.h"\n'
                "#include <fcntl.h>\n"
                "#include <string.h>\n"
                "#include <unistd.h>\n"
                "int main(int argc, char **argv) {\n"
                "    (void)argc;\n"
                "    int dfd = open(argv[1], O_RDONLY | O_DIRECTORY);\n"
                "    if (dfd < 0) return 10;\n"
                '    if (oc_absent_at(dfd, "") != 0) return 11;\n'
                '    if (oc_absent_at(dfd, "/does-not-exist-oc-test") != 0) return 12;\n'
                '    if (oc_absent_at(dfd, "has_nul.txt") != 0) return 13;\n'
                '    if (oc_absent_at(dfd, "genuinely-absent") != 1) return 14;\n'
                "    close(dfd);\n"
                "    char dummy = 0x5a;\n"
                '    char *av[] = {"/bin/echo", "hi", 0};\n'
                '    if (oc_run_cmd_io("/bin/echo", av, -1, -1, &dummy, 0, -1) != 0) return 15;\n'
                "    if (dummy != 0x5a) return 16;\n"
                '    char acc_ok[] = "0|0|-|755:0:0|600:0:0|18446744073709551615\\n";\n'
                '    char acc_ov[] = "0|0|-|755:0:0|600:0:0|18446744073709551616\\n";\n'
                "    char *f[6];\n"
                "    if (!oc_access(acc_ok, f)) return 17;\n"
                "    if (oc_access(acc_ov, f)) return 18;\n"
                "    int nfd = open(argv[2], O_RDONLY);\n"
                "    if (nfd < 0) return 19;\n"
                "    OcRStream rs = {0}; rs.fd = nfd; rs.limit = 1024;\n"
                "    char line[64]; int nl = 0;\n"
                "    if (oc_rstream_line(&rs, line, sizeof line, &nl) != -1) return 20;\n"
                "    close(nfd);\n"
                "    /* oc_access_compose must reject OpenSSH Match= keyword delimiter. */\n"
                "    int rfd = open(argv[3], O_RDONLY | O_DIRECTORY);\n"
                "    int dfd2 = open(argv[4], O_RDONLY | O_DIRECTORY);\n"
                "    int wfd = open(argv[5], O_RDONLY | O_DIRECTORY);\n"
                "    if (rfd < 0 || dfd2 < 0 || wfd < 0) return 21;\n"
                '    if (oc_access_compose(rfd, argv[3], dfd2, argv[6], argv[7], 0, wfd, "work",\n'
                '                          "0", "1", argv[8], oc_owner(), oc_group()) != 0) return 22;\n'
                "    close(wfd); close(dfd2); close(rfd);\n"
                "    /* oc_version_region_text / oc_version_text_ok must enforce exact (ver, patch, flavor) tuples. */\n"
                '    char vok_na[] = "JCI_SW_VER=\\"MAZ_CMU-150_74.00.324\\"\\nJCI_SW_VER_PATCH=\\"A\\"\\nJCI_SW_FLAVOR=\\"cmu150_NA\\"\\n";\n'
                '    char vok_eu[] = "JCI_SW_VER=\\"MAZ_CMU-150_74.00.324\\"\\nJCI_SW_VER_PATCH=\\"A\\"\\nJCI_SW_FLAVOR=\\"cmu150_EU\\"\\n";\n'
                '    char vok_adr[] = "JCI_SW_VER=\\"MAZ_CMU-150_74.00.333\\"\\nJCI_SW_VER_PATCH=\\"A\\"\\nJCI_SW_FLAVOR=\\"cmu150_ADR\\"\\n";\n'
                '    char vno_nl[] = "JCI_SW_VER=\\"MAZ_CMU-150_74.00.324\\"\\nJCI_SW_VER_PATCH=\\"A\\"\\nJCI_SW_FLAVOR=\\"cmu150_NA\\"";\n'
                '    char vextra[] = "JCI_SW_VER=\\"MAZ_CMU-150_74.00.324\\"\\nJCI_SW_VER=\\"OTHER\\"\\nJCI_SW_VER_PATCH=\\"A\\"\\nJCI_SW_FLAVOR=\\"cmu150_NA\\"\\n";\n'
                '    char vbad_na333[] = "JCI_SW_VER=\\"MAZ_CMU-150_74.00.333\\"\\nJCI_SW_VER_PATCH=\\"A\\"\\nJCI_SW_FLAVOR=\\"cmu150_NA\\"\\n";\n'
                '    char vbad_eu333[] = "JCI_SW_VER=\\"MAZ_CMU-150_74.00.333\\"\\nJCI_SW_VER_PATCH=\\"A\\"\\nJCI_SW_FLAVOR=\\"cmu150_EU\\"\\n";\n'
                '    char vbad_adr324[] = "JCI_SW_VER=\\"MAZ_CMU-150_74.00.324\\"\\nJCI_SW_VER_PATCH=\\"A\\"\\nJCI_SW_FLAVOR=\\"cmu150_ADR\\"\\n";\n'
                '    char vbad_jp[] = "JCI_SW_VER=\\"MAZ_CMU-150_74.00.324\\"\\nJCI_SW_VER_PATCH=\\"A\\"\\nJCI_SW_FLAVOR=\\"cmu150_JP\\"\\n";\n'
                "    if (oc_version_region_text(vok_na) != OC_REGION_NA) return 23;\n"
                "    if (oc_version_region_text(vok_eu) != OC_REGION_EU) return 28;\n"
                "    if (oc_version_region_text(vok_adr) != OC_REGION_ADR) return 29;\n"
                "    if (oc_version_text_ok(vno_nl)) return 24;\n"
                "    if (oc_version_text_ok(vextra)) return 25;\n"
                "    if (oc_version_text_ok(vbad_na333)) return 30;\n"
                "    if (oc_version_text_ok(vbad_eu333)) return 31;\n"
                "    if (oc_version_text_ok(vbad_adr324)) return 32;\n"
                "    if (oc_version_text_ok(vbad_jp)) return 33;\n"
                "    if (!oc_equal(oc_root_digest_for(OC_REGION_NA, 11), oc_root_digests[11])) return 34;\n"
                "    if (!oc_equal(oc_root_digest_for(OC_REGION_EU, 11), oc_device_master_eu_adr_digest)) return 35;\n"
                "    if (!oc_equal(oc_root_digest_for(OC_REGION_ADR, 11), oc_device_master_eu_adr_digest)) return 36;\n"
                "    if (!oc_equal(oc_root_digest_for(OC_REGION_NA, 18), oc_root_digests[18])) return 37;\n"
                "    if (!oc_equal(oc_root_digest_for(OC_REGION_EU, 18), oc_root_digests[18])) return 38;\n"
                "    if (!oc_equal(oc_root_digest_for(OC_REGION_ADR, 18), oc_lvds_adr_digest)) return 39;\n"
                "    if (!oc_equal(oc_wl128x_digest_for(OC_REGION_EU), oc_wl128x_pin.digest)) return 40;\n"
                "    if (!oc_equal(oc_wl128x_digest_for(OC_REGION_ADR), oc_wl128x_adr_digest)) return 41;\n"
                "    if (!oc_equal(oc_wl128x_composed_for(OC_REGION_EU), oc_wl128x_composed_na_eu_digest)) return 42;\n"
                "    if (!oc_equal(oc_wl128x_composed_for(OC_REGION_ADR), oc_wl128x_composed_adr_digest)) return 43;\n"
                "    if (oc_root_digest_for(OC_REGION_UNKNOWN, 11) != 0) return 44;\n"
                "    if (oc_root_digest_for(OC_REGION_UNKNOWN, 18) != 0) return 45;\n"
                "    if (oc_wl128x_digest_for(OC_REGION_UNKNOWN) != 0) return 46;\n"
                "    if (oc_wl128x_composed_for(OC_REGION_UNKNOWN) != 0) return 47;\n"
                '    if (oc_vui_plugin_allowed(OC_REGION_UNKNOWN, "vui_plugin_dab.so")) return 48;\n'
                '    if (oc_vui_plugin_allowed(OC_REGION_NA, "vui_plugin_dab.so")) return 49;\n'
                '    if (!oc_vui_plugin_allowed(OC_REGION_EU, "vui_plugin_dab.so")) return 50;\n'
                '    if (oc_vui_plugin_allowed(OC_REGION_EU, "vui_plugin_xmaudio.so")) return 51;\n'
                '    if (oc_vui_plugin_allowed(OC_REGION_ADR, "vui_plugin_xmdata.xml")) return 52;\n'
                "    /* oc_factory_wireless must classify shell exec/signal failures (>=126) as unavailable (2). */\n"
                "    int wroot = open(argv[9], O_RDONLY | O_DIRECTORY);\n"
                "    if (wroot < 0) return 26;\n"
                "    if (oc_factory_wireless(wroot, argv[9]) != 2) return 27;\n"
                "    close(wroot);\n"
                "    return 0;\n"
                "}\n"
            )
            rdir = d / "root"
            ddir = d / "data"
            wdir = d / "work"
            sdir = d / "sess"
            (rdir / "etc").mkdir(parents=True, mode=0o700)
            (rdir / "etc/passwd").write_text("cmu:x:0:0:root:/root:/bin/sh\n")
            (ddir / "keys").mkdir(parents=True, mode=0o700)
            (ddir / "snapshots").mkdir(parents=True, mode=0o700)
            wdir.mkdir(mode=0o700)
            sdir.mkdir(mode=0o700)
            key_bytes = b"ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQTest test@host\n"
            kid = hashlib.sha256(key_bytes).hexdigest()
            kf = ddir / "keys" / f"{kid}.cmu"
            kf.write_bytes(key_bytes)
            kf.chmod(0o600)
            snap_tmp = ddir / "snapshots/.tmp"
            snap_tmp.mkdir(mode=0o700)
            (snap_tmp / "autostart").write_text("#!/bin/sh\n")
            (snap_tmp / "autostart").chmod(0o600)
            (snap_tmp / "config").write_text("-|0|0|enable|755:0:0\n")
            (snap_tmp / "config").chmod(0o600)
            (snap_tmp / "dependencies").write_text(
                f"{hashlib.sha256(b'x').hexdigest()}  root/autostart\n"
            )
            (snap_tmp / "dependencies").chmod(0o600)
            (snap_tmp / "runlogin").write_text("#!/bin/sh\n")
            (snap_tmp / "runlogin").chmod(0o600)
            (snap_tmp / "sshd.conf").write_text(
                "AuthorizedKeysFile .ssh/authorized_keys\nMatch=User root\n"
            )
            (snap_tmp / "sshd.conf").chmod(0o600)
            (snap_tmp / "access").write_text("0|0|-|755:0:0|600:0:0|-\n")
            (snap_tmp / "access").chmod(0o600)
            mf_txt = "".join(
                f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                for p in sorted(snap_tmp.iterdir())
            )
            (snap_tmp / "files.sha256").write_text(mf_txt)
            (snap_tmp / "files.sha256").chmod(0o600)
            base_id = hashlib.sha256(mf_txt.encode()).hexdigest()
            snap_tmp.rename(ddir / "snapshots" / base_id)
            subprocess.run(
                [
                    "clang",
                    "-DOC_HOST",
                    "-O2",
                    "-fsanitize=address,undefined",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    f"-I{ASSETS / 'core'}",
                    str(src),
                    str(ASSETS / "core/oc-io.c"),
                    str(ASSETS / "core/oc-hash.c"),
                    str(ASSETS / "core/oc-manifest.c"),
                    str(ASSETS / "core/oc-record.c"),
                    str(ASSETS / "core/oc-config.c"),
                    str(ASSETS / "core/oc-guard.c"),
                    str(ASSETS / "core/oc-root.c"),
                    str(ASSETS / "core/oc-access.c"),
                    str(ASSETS / "core/oc-txn.c"),
                    str(ASSETS / "core/oc-render.c"),
                    "-o",
                    str(exe),
                ],
                check=True,
                timeout=20,
            )
            wroot = d / "wroot"
            (wroot / "jci/scripts").mkdir(parents=True, mode=0o700)
            bsh = wroot / "jci/scripts/get_board_type.sh"
            bsh.write_bytes(b"#!/bin/sh\nexit 127\n")
            bsh.chmod(0o700)
            wpins = d / "wpins.txt"
            wpins.write_text(f"root/board.sh={hashlib.sha256(bsh.read_bytes()).hexdigest()}\n")
            r = subprocess.run(
                [
                    str(exe),
                    str(d),
                    str(nul_file),
                    str(rdir),
                    str(ddir),
                    str(wdir),
                    str(sdir),
                    base_id,
                    kid,
                    str(wroot),
                ],
                env={
                    **os.environ,
                    "OC_HOST_NONROOT": "1",
                    "OC_HOST_SSHD": "/usr/bin/true",
                    "OC_HOST_PINS": str(wpins),
                },
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))

    def test_aa_devices_connect_disconnect_and_usb_rejection(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            root = d / "oc"
            sess = root / "sessions/session-inst01"
            usb_sess = root / "sessions/session-usb001"
            sess.mkdir(parents=True, mode=0o700)
            usb_sess.mkdir(parents=True, mode=0o700)
            feat = root / "feature"
            feat.mkdir(parents=True, mode=0o700)
            (feat / "aa-wireless.on").write_text("")
            (root / "runtime").symlink_to(sess)
            (root / "usb-runtime").symlink_to(usb_sess)
            tok = "a" * 32
            (sess / "token").write_text(tok + "\n")
            (usb_sess / "token").write_text(tok + "\n")

            # Build real 276-byte AvailablePairedListResp records (1 iPhone WCP + 1 Android with quote).
            def rec(mac_hex, name, dev_id, wcp):
                b = bytearray(276)
                b[0:6] = bytes.fromhex(mac_hex)
                nb = name.encode("utf-8")
                b[6 : 6 + len(nb)] = nb
                b[256:260] = dev_id.to_bytes(4, "little")
                b[260:264] = (0xAF if wcp else 0x6F).to_bytes(4, "little")
                b[264:268] = (1 if wcp else 0).to_bytes(4, "little")
                return bytes(b)

            raw_bytes = rec("58e28f4590a9", "iPhone", 1, 1) + rec(
                "747446b0ed51", 'Pixel "7a"\\Pro', 3, 0
            )
            hex_dump = " ".join(f"{x:02x}" for x in raw_bytes)
            mon_out = (
                "signal sender=org.freedesktop.DBus member=NameAcquired\n"
                "signal sender=:1.1 member=AvailablePairedListResp\n"
                "   uint32 2\n"
                "   struct {\n"
                f"      array of bytes [ {hex_dump} ]\n"
                "   }\n"
            )
            calls_log = d / "dbus.log"
            mon_fail = d / "mon_fail"
            mon_fail_once = d / "mon_fail_once"
            mon_trunc = d / "mon_trunc"
            mock_mon = d / "mock-dbus-monitor"
            mock_mon.write_text(
                f"""#!/bin/sh
if [ -f "{mon_fail}" ]; then exit 1; fi
if [ -f "{mon_fail_once}" ]; then rm -f "{mon_fail_once}"; exit 1; fi
if [ -f "{mon_trunc}" ]; then
  printf 'signal sender=:1.1 member=AvailablePairedListResp\\n   uint32 9999999999'
  exit 0
fi
cat <<'EOF'
{mon_out}EOF
sleep 2
"""
            )
            mock_mon.chmod(0o755)
            mock_send = d / "mock-dbus-send"
            cp_stopped = d / "cp_stopped"
            cp_fail_once = d / "cp_fail_once"
            hfp_conn = d / "hfp_conn"
            hfp_polls = d / "hfp_polls"
            aa_disc = d / "aa_disc"
            mock_send.write_text(
                f"""#!/bin/sh
echo "$@" >> "{calls_log}"
case "$*" in
  *OpenConnectCtl*string:disconnect*)
    if [ "${{MOCK_DISC_SIG_FAIL:-0}}" = "1" ]; then exit 1; fi
    if [ "${{MOCK_DISC_STICKY:-0}}" != "1" ]; then touch "{aa_disc}"; fi ;;
  *NotifyTerminateCPAndLaunchAADialogResult*)
    if [ "${{MOCK_CP_STICKY:-0}}" != "1" ]; then touch "{cp_stopped}"; fi
    echo "   uint32 0" ;;
  *ConnectRequestHfpAndAvp*)
    rm -f "{hfp_polls}"
    if [ "${{MOCK_HFP_FAIL:-0}}" != "1" ] && [ "${{MOCK_HFP_DELAY_POLLS:-0}}" = "0" ]; then touch "{hfp_conn}"; fi
    echo "   int32 100" ;;
  *GetStatusMenuInfo*)
    if [ "${{MOCK_AA_STATUS_FAIL:-0}}" = "1" ]; then exit 1
    elif [ -f "{aa_disc}" ]; then echo "   boolean false"
    else echo "   boolean ${{MOCK_AA_ACTIVE:-true}}"
    fi ;;
  *GetConnectDeviceInfo*)
    if [ "${{MOCK_CP_FAIL:-0}}" = "1" ]; then exit 1
    elif [ -f "{cp_fail_once}" ]; then rm -f "{cp_fail_once}"; exit 1
    elif [ "${{MOCK_CP_MALFORMED:-0}}" = "1" ]; then
      printf '   struct {{\\n      string "no-bool"\\n   }}\\n'
    elif [ "${{MOCK_CP_MALFORMED:-0}}" = "2" ]; then
      printf '   boolean trueish\\n'
    elif [ "${{MOCK_CP_MALFORMED:-0}}" = "3" ]; then
      printf '   boolean false1\\n   boolean true\\n'
    elif [ "${{MOCK_CP_SPOOF:-0}}" = "1" ]; then
      printf '   struct {{\\n      string "boolean false"\\n      boolean true\\n   }}\\n'
    elif [ -f "{cp_stopped}" ]; then echo "   boolean false"
    else echo "   boolean ${{MOCK_CP_ACTIVE:-false}}"
    fi ;;
  *QueryConnectStatus*)
    if [ "${{MOCK_HFP_TRUNC:-0}}" = "1" ]; then
      printf '   int32 1\\n   int32 -'
    elif [ "${{MOCK_HFP_DELAY_POLLS:-0}}" != "0" ]; then
      n=0
      if [ -f "{hfp_polls}" ]; then n=$(cat "{hfp_polls}"); fi
      n=$((n + 1))
      printf '%s\\n' "$n" > "{hfp_polls}"
      if [ "$n" -gt "${{MOCK_HFP_DELAY_POLLS}}" ]; then
        printf "   int32 1\\n   int32 3\\n   int32 3\\n   int32 100\\n"
      else
        printf "   int32 1\\n   int32 6\\n   int32 0\\n   int32 100\\n"
      fi
    elif [ -f "{hfp_conn}" ]; then
      printf "   int32 1\\n   int32 3\\n   int32 3\\n   int32 100\\n"
    else
      printf "   int32 1\\n   int32 ${{MOCK_HFP_STATE:-3}}\\n   int32 ${{MOCK_HFP_ID:-3}}\\n   int32 100\\n"
    fi ;;
  *) echo "   int32 100" ;;
esac
"""
            )
            mock_send.chmod(0o755)

            api = host_api()
            env = {
                **os.environ,
                "OC_HOST_DBUS_SEND": str(mock_send),
                "OC_HOST_DBUS_MONITOR": str(mock_mon),
            }

            def post(token_file, body, extra_env=None):
                req = (
                    f"POST /control HTTP/1.0\r\n"
                    f"Content-Type: text/plain\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n{body}"
                ).encode()
                e = {**env, **(extra_env or {})}
                res = subprocess.run(
                    [str(api), str(token_file)],
                    input=req,
                    capture_output=True,
                    env=e,
                    timeout=20,
                )
                self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", "replace"))
                hdr, payload = res.stdout.decode("utf-8").split("\r\n\r\n", 1)
                return hdr, json.loads(payload)

            # 1. Installed session aa|devices parses paired list, JSON-escapes name, and flags connected device.
            hdr, data = post(sess / "token", f"{tok}|-|aa|devices|-|-")
            self.assertIn("200 OK", hdr)
            self.assertEqual(data["ok"], True)
            self.assertEqual(data["aaActive"], True)
            self.assertEqual(data["carplayActive"], False)
            self.assertEqual(data["hfpDeviceId"], 3)
            self.assertEqual(len(data["devices"]), 2)
            self.assertEqual(
                data["devices"][0],
                {
                    "id": 1,
                    "name": "iPhone",
                    "mac": "58:E2:8F:45:90:A9",
                    "wcp": True,
                    "connected": False,
                },
            )
            self.assertEqual(
                data["devices"][1],
                {
                    "id": 3,
                    "name": 'Pixel "7a"\\Pro',
                    "mac": "74:74:46:B0:ED:51",
                    "wcp": False,
                    "connected": True,
                },
            )

            # 2. aa|connect while CarPlay active calls NotifyTerminateCPAndLaunchAADialogResult,
            #    connects HFP, waits for HFP Connected, then emits OpenConnectCtl("connect").
            calls_log.unlink(missing_ok=True)
            cp_stopped.unlink(missing_ok=True)
            hfp_conn.unlink(missing_ok=True)
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|connect|3|-",
                {
                    "MOCK_AA_ACTIVE": "false",
                    "MOCK_CP_ACTIVE": "true",
                    "MOCK_HFP_STATE": "6",
                    "MOCK_HFP_ID": "0",
                },
            )
            self.assertIn("200 OK", hdr)
            self.assertEqual(data, {"ok": True, "id": 3, "switched": True})
            logged = calls_log.read_text()
            self.assertIn(
                "com.jci.aapa.NotifyTerminateCPAndLaunchAADialogResult boolean:true", logged
            )
            self.assertIn("com.jci.bca.ConnectRequestHfpAndAvp uint32:3", logged)
            self.assertIn(
                "com.jci.aapa.OpenConnectCtl string:connect uint32:3 string:74:74:46:B0:ED:51",
                logged,
            )
            self.assertLess(
                logged.index("NotifyTerminateCPAndLaunchAADialogResult"),
                logged.index("ConnectRequestHfpAndAvp"),
            )
            self.assertLess(
                logged.index("ConnectRequestHfpAndAvp"),
                logged.index("OpenConnectCtl string:connect"),
            )

            # 3. aa|disconnect emits OpenConnectCtl("disconnect", id, "") WITHOUT calling
            #    DisconnectAll (preserves active Bluetooth HFP calls!) and polls until
            #    GetStatusMenuInfo reports false (early break).
            calls_log.unlink(missing_ok=True)
            aa_disc.unlink(missing_ok=True)
            hdr, data = post(sess / "token", f"{tok}|-|aa|disconnect|3|-", {"OC_HOST_POLL_MS": "1"})
            self.assertEqual(data, {"ok": True, "id": 3})
            logged = calls_log.read_text()
            self.assertIn("com.jci.aapa.OpenConnectCtl string:disconnect uint32:3 string:", logged)
            self.assertNotIn("com.jci.bca.DisconnectAll", logged)
            self.assertEqual(logged.count("com.jci.aapa.GetStatusMenuInfo"), 1)
            aa_disc.unlink(missing_ok=True)

            # 3b. aa|disconnect returns disconnect_timeout if AA remains active (e.g. wired AA),
            #     and disconnect_failed if the disconnect signal or status queries fail.
            calls_log.unlink(missing_ok=True)
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|disconnect|3|-",
                {"OC_HOST_POLL_MS": "1", "MOCK_DISC_STICKY": "1"},
            )
            self.assertEqual(data, {"ok": False, "error": "disconnect_timeout"})
            self.assertEqual(calls_log.read_text().count("com.jci.aapa.GetStatusMenuInfo"), 8)
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|disconnect|3|-",
                {"OC_HOST_POLL_MS": "1", "MOCK_DISC_SIG_FAIL": "1"},
            )
            self.assertEqual(data, {"ok": False, "error": "disconnect_failed"})
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|disconnect|3|-",
                {"OC_HOST_POLL_MS": "1", "MOCK_DISC_STICKY": "1", "MOCK_AA_STATUS_FAIL": "1"},
            )
            self.assertEqual(data, {"ok": False, "error": "disconnect_failed"})

            # 3c. Single-flight aa-ctl.lock rejects concurrent connect/disconnect with busy.
            import fcntl
            import socket

            lock_path = sess / "aa-ctl.lock"
            with open(lock_path, "wb") as lf:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                hdr, data = post(sess / "token", f"{tok}|-|aa|connect|3|-")
                self.assertEqual(data, {"ok": False, "error": "busy"})
                hdr, data = post(sess / "token", f"{tok}|-|aa|disconnect|3|-")
                self.assertEqual(data, {"ok": False, "error": "busy"})
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

            # 3d. Real loopback TCP client close (browser xhr.abort -> TCP FIN / CLOSE_WAIT)
            #     is detected by oc_poll_hup(1), aborting aa|connect early without emitting
            #     OpenConnectCtl("connect") and releasing aa-ctl.lock cleanly.
            calls_log.unlink(missing_ok=True)
            hfp_conn.unlink(missing_ok=True)
            hfp_polls.unlink(missing_ok=True)
            srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv_sock.bind(("127.0.0.1", 0))
            srv_sock.listen(1)
            port = srv_sock.getsockname()[1]
            cli_sock = socket.create_connection(("127.0.0.1", port), timeout=5)
            acc_sock, _ = srv_sock.accept()
            srv_sock.close()
            try:
                body = f"{tok}|-|aa|connect|3|-"
                req = (
                    f"POST /control HTTP/1.0\r\n"
                    f"Content-Type: text/plain\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n{body}"
                ).encode()
                abort_env = {
                    **env,
                    "OC_HOST_POLL_MS": "50",
                    "MOCK_AA_ACTIVE": "false",
                    "MOCK_CP_ACTIVE": "false",
                    "MOCK_HFP_STATE": "6",
                    "MOCK_HFP_ID": "0",
                    "MOCK_HFP_FAIL": "1",
                }
                proc = subprocess.Popen(
                    [str(api), str(sess / "token")],
                    stdin=acc_sock.fileno(),
                    stdout=acc_sock.fileno(),
                    stderr=subprocess.PIPE,
                    env=abort_env,
                )
                acc_sock.close()
                cli_sock.sendall(req)
                # Read HTTP 200 header (matching Opera 12), then abort via TCP FIN close().
                hdr_bytes = b""
                cli_sock.settimeout(5)
                while b"\r\n\r\n" not in hdr_bytes:
                    chunk = cli_sock.recv(512)
                    if not chunk:
                        break
                    hdr_bytes += chunk
                self.assertIn(b"200 OK", hdr_bytes)
                cli_sock.close()
                proc.wait(timeout=5)
                if proc.stderr:
                    proc.stderr.close()
            finally:
                cli_sock.close()
            self.assertNotIn("OpenConnectCtl string:connect", calls_log.read_text())
            # Lock must be immediately free after aborted connect exits.
            with open(lock_path, "wb") as lf:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

            # 4. Failure & security edge cases (B4, B5, I1, I2, I6):
            # 4a. Phone name containing "boolean false" cannot spoof GetConnectDeviceInfo (I2).
            hdr, data = post(sess / "token", f"{tok}|-|aa|devices|-|-", {"MOCK_CP_SPOOF": "1"})
            self.assertEqual(data["ok"], True)
            self.assertEqual(data["carplayActive"], True)

            # 4b. Monitor failure or truncated response returns query_failed (not fake empty list, I1/B4).
            mon_fail.write_text("1")
            hdr, data = post(sess / "token", f"{tok}|-|aa|devices|-|-")
            mon_fail.unlink()
            self.assertEqual(data, {"ok": False, "error": "query_failed"})
            mon_trunc.write_text("1")
            hdr, data = post(sess / "token", f"{tok}|-|aa|devices|-|-")
            mon_trunc.unlink()
            self.assertEqual(data, {"ok": False, "error": "query_failed"})

            # 4c. Truncated int32 in QueryConnectStatus returns hfpDeviceId=0 safely without OOB read (B4).
            hdr, data = post(sess / "token", f"{tok}|-|aa|devices|-|-", {"MOCK_HFP_TRUNC": "1"})
            self.assertEqual(data["ok"], True)
            self.assertEqual(data["hfpDeviceId"], 0)

            # 4d. CarPlay fails to stop -> carplay_active error and NO OpenConnectCtl("connect") (B5).
            calls_log.unlink(missing_ok=True)
            cp_stopped.unlink(missing_ok=True)
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|connect|3|-",
                {"MOCK_AA_ACTIVE": "false", "MOCK_CP_ACTIVE": "true", "MOCK_CP_STICKY": "1"},
            )
            self.assertEqual(data, {"ok": False, "error": "carplay_active"})
            self.assertNotIn("OpenConnectCtl string:connect", calls_log.read_text())

            # 4e-delay. Slow HFP connect (13 pending polls, succeeding on the 14th poll = 7.0 s
            # at 500 ms under WL1285Q BT/Wi-Fi coex) succeeds instead of prematurely failing at
            # the old 5.0 s limit.
            calls_log.unlink(missing_ok=True)
            cp_stopped.unlink(missing_ok=True)
            hfp_conn.unlink(missing_ok=True)
            hfp_polls.unlink(missing_ok=True)
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|connect|3|-",
                {
                    "MOCK_AA_ACTIVE": "false",
                    "MOCK_CP_ACTIVE": "true",
                    "MOCK_HFP_STATE": "6",
                    "MOCK_HFP_ID": "0",
                    "MOCK_HFP_DELAY_POLLS": "13",
                    "OC_HOST_POLL_MS": "10",
                },
            )
            self.assertEqual(data, {"ok": True, "id": 3, "switched": True})
            delay_log = calls_log.read_text()
            self.assertIn(
                "com.jci.aapa.OpenConnectCtl string:connect uint32:3 string:74:74:46:B0:ED:51",
                delay_log,
            )
            # 1 initial query + 1 post-CarPlay-stop re-query + 14 wait-loop polls = 16 calls.
            self.assertEqual(delay_log.count("com.jci.bca.QueryConnectStatus"), 16)

            # 4e. HFP fails to connect after full 24-poll (12 s) budget -> hfp_timeout error
            # and NO OpenConnectCtl("connect") (B5).
            calls_log.unlink(missing_ok=True)
            hfp_conn.unlink(missing_ok=True)
            hfp_polls.unlink(missing_ok=True)
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|connect|3|-",
                {
                    "MOCK_AA_ACTIVE": "false",
                    "MOCK_CP_ACTIVE": "false",
                    "MOCK_HFP_STATE": "6",
                    "MOCK_HFP_ID": "0",
                    "MOCK_HFP_FAIL": "1",
                    "OC_HOST_POLL_MS": "10",
                },
            )
            self.assertEqual(data, {"ok": False, "error": "hfp_timeout"})
            fail_log = calls_log.read_text()
            self.assertNotIn("OpenConnectCtl string:connect", fail_log)
            # 1 initial query + 24 wait-loop polls = 25 QueryConnectStatus calls.
            self.assertEqual(fail_log.count("com.jci.bca.QueryConnectStatus"), 25)

            # 4e-m6. M6: aa|connect must NOT fail open on aa_fetch_paired() < 0, unknown device,
            # or aa_query_carplay_active() < 0; retries once transiently and fails closed otherwise.
            # Persistent paired-list failure -> retries once, returns query_failed, zero connect calls.
            calls_log.unlink(missing_ok=True)
            mon_fail.write_text("1")
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|connect|3|-",
                {"OC_HOST_POLL_MS": "10"},
            )
            mon_fail.unlink()
            self.assertEqual(data, {"ok": False, "error": "query_failed"})
            m6_log = calls_log.read_text()
            self.assertEqual(m6_log.count("com.jci.bca.AvailablePairedDeviceList"), 2)
            self.assertNotIn("ConnectRequestHfpAndAvp", m6_log)
            self.assertNotIn("OpenConnectCtl string:connect", m6_log)

            # Transient paired-list failure -> retries once and succeeds with authoritative MAC.
            calls_log.unlink(missing_ok=True)
            mon_fail_once.write_text("1")
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|connect|3|-",
                {
                    "MOCK_AA_ACTIVE": "false",
                    "MOCK_CP_ACTIVE": "false",
                    "MOCK_HFP_STATE": "3",
                    "MOCK_HFP_ID": "3",
                    "OC_HOST_POLL_MS": "10",
                },
            )
            self.assertEqual(data, {"ok": True, "id": 3, "switched": False})
            m6_log = calls_log.read_text()
            self.assertEqual(m6_log.count("com.jci.bca.AvailablePairedDeviceList"), 2)
            self.assertIn(
                "com.jci.aapa.OpenConnectCtl string:connect uint32:3 string:74:74:46:B0:ED:51",
                m6_log,
            )

            # Paired list succeeds but requested id is absent -> invalid_device (no empty-MAC connect).
            calls_log.unlink(missing_ok=True)
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|connect|9|-",
                {"OC_HOST_POLL_MS": "10"},
            )
            self.assertEqual(data, {"ok": False, "error": "invalid_device"})
            m6_log = calls_log.read_text()
            self.assertNotIn("ConnectRequestHfpAndAvp", m6_log)
            self.assertNotIn("OpenConnectCtl string:connect", m6_log)

            # Persistent CarPlay status query failure (dbus error or malformed output, including
            # trailing token junk like boolean trueish / false1) -> retries once, returns
            # query_failed, and NEVER skips CarPlay teardown or emits OpenConnectCtl.
            for extra in (
                {"MOCK_CP_FAIL": "1"},
                {"MOCK_CP_MALFORMED": "1"},
                {"MOCK_CP_MALFORMED": "2"},
                {"MOCK_CP_MALFORMED": "3"},
            ):
                calls_log.unlink(missing_ok=True)
                hdr, data = post(
                    sess / "token",
                    f"{tok}|-|aa|connect|3|-",
                    {**extra, "OC_HOST_POLL_MS": "10"},
                )
                self.assertEqual(data, {"ok": False, "error": "query_failed"})
                m6_log = calls_log.read_text()
                self.assertEqual(m6_log.count("com.jci.carplay.GetConnectDeviceInfo"), 2)
                self.assertNotIn("ConnectRequestHfpAndAvp", m6_log)
                self.assertNotIn("OpenConnectCtl string:connect", m6_log)

            # Transient CarPlay status failure followed by boolean true -> retries once, terminates
            # CarPlay properly, and completes handoff with switched=True.
            calls_log.unlink(missing_ok=True)
            cp_stopped.unlink(missing_ok=True)
            hfp_conn.unlink(missing_ok=True)
            cp_fail_once.write_text("1")
            hdr, data = post(
                sess / "token",
                f"{tok}|-|aa|connect|3|-",
                {
                    "MOCK_AA_ACTIVE": "false",
                    "MOCK_CP_ACTIVE": "true",
                    "MOCK_HFP_STATE": "6",
                    "MOCK_HFP_ID": "0",
                    "OC_HOST_POLL_MS": "10",
                },
            )
            self.assertEqual(data, {"ok": True, "id": 3, "switched": True})
            m6_log = calls_log.read_text()
            self.assertIn(
                "com.jci.aapa.NotifyTerminateCPAndLaunchAADialogResult boolean:true", m6_log
            )
            self.assertIn(
                "com.jci.aapa.OpenConnectCtl string:connect uint32:3 string:74:74:46:B0:ED:51",
                m6_log,
            )

            # 4f. Closed installed session or missing feature/aa-wireless.on is strictly refused (I6).
            (sess / "closed").write_text("1\n")
            hdr, data = post(sess / "token", f"{tok}|-|aa|devices|-|-")
            self.assertEqual(data, {"ok": False, "error": "invalid_request"})
            (sess / "closed").unlink()
            (feat / "aa-wireless.on").unlink()
            hdr, data = post(sess / "token", f"{tok}|-|aa|devices|-|-")
            self.assertEqual(data, {"ok": False, "error": "invalid_request"})
            (feat / "aa-wireless.on").write_text("")

            # 5. USB session is strictly refused for aa ops.
            hdr, data = post(usb_sess / "token", f"{tok}|-|aa|devices|-|-")
            self.assertEqual(data, {"ok": False, "error": "invalid_request"})

            # 6. Invalid device IDs and non-dash fields[1] are rejected with 400.
            for bad_body in (f"{tok}|-|aa|connect|0|-", f"{tok}|{'b' * 32}|aa|devices|-|-"):
                req = (
                    f"POST /control HTTP/1.0\r\nContent-Type: text/plain\r\n"
                    f"Content-Length: {len(bad_body)}\r\n\r\n{bad_body}"
                ).encode()
                r = subprocess.run(
                    [str(api), str(sess / "token")],
                    input=req,
                    capture_output=True,
                    env=env,
                    timeout=10,
                )
                self.assertIn(b"400 Bad Request", r.stdout)

    def test_export_diag_dual_usb_tiebreaker_and_timeout(self):
        """oc_handle_export_diag uses 30 s --write-diag timeout and breaks dual-USB ties via open-connect-log."""
        api_src = (ASSETS / "core/oc-api.c").read_text()
        self.assertIn('"-t","30",inst_path,"--write-diag","manual"', api_src)
        self.assertNotIn('"-t","15",inst_path,"--write-diag","manual"', api_src)

        api_bin = host_api()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram = root / "tmp/open-connect"
            data = root / "tmp/mnt/data_persist/open-connect"
            sess = ram / "sessions/session-dg0001"
            vol1 = root / "tmp/mnt/sda1"
            vol2 = root / "tmp/mnt/sdb1"
            for d in (
                ram,
                sess,
                data,
                data / "packages",
                data / "snapshots",
                root / "proc/self",
                vol1,
                vol2,
            ):
                d.mkdir(parents=True, exist_ok=True)
            for d in (ram, ram / "sessions", sess, data, data / "packages", data / "snapshots"):
                d.chmod(0o700)
            (ram / "lock").write_bytes(b"")
            (ram / "lock").chmod(0o600)
            (ram / "runtime").symlink_to(sess)

            invoked = root / "install.invoked"
            pkg_dir = data / "packages/.pkg"
            pkg_dir.mkdir(mode=0o700)
            for name in ("VERSION", "services.tsv"):
                shutil.copyfile(ASSETS / name, pkg_dir / name)
                (pkg_dir / name).chmod(0o600)
            (pkg_dir / "session.sh").write_text("#!/bin/sh\nprintf 'stub-body\\n'\n")
            (pkg_dir / "session.sh").chmod(0o600)
            (pkg_dir / "install").write_text(
                f'#!/bin/sh\nprintf "%s\\n" "$*" > "{invoked}"\nexit 0\n'
            )
            (pkg_dir / "install").chmod(0o700)
            pmf = "".join(
                f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                for p in sorted(pkg_dir.iterdir())
            )
            (pkg_dir / "files.sha256").write_text(pmf)
            (pkg_dir / "files.sha256").chmod(0o600)
            pkg_id = hashlib.sha256(pmf.encode()).hexdigest()
            pkg = data / "packages" / pkg_id
            pkg_dir.rename(pkg)
            shutil.copyfile(pkg / "files.sha256", sess / "files.sha256")
            shutil.copyfile(pkg / "VERSION", sess / "VERSION")

            snap_work = data / "snapshots/.snap"
            snap_work.mkdir(mode=0o700)
            cfg = (
                f"OC2\nbase=0\ncarplay-autoshow=0\nmetadata=755:{os.getuid()}:{os.getgid()}\n"
                f"nvram=absent\npackage={pkg_id}\nservice-ids=android-auto,pandora,siriusxm\n"
                "service.android-auto=1\nservice.pandora=1\nservice.siriusxm=1\n"
                "touch=0\nwarning=0\nwireless=0\n"
            )
            (snap_work / "config").write_text(cfg)
            (snap_work / "config").chmod(0o600)
            smf = f"{hashlib.sha256(cfg.encode()).hexdigest()}  config\n"
            (snap_work / "files.sha256").write_text(smf)
            (snap_work / "files.sha256").chmod(0o600)
            snap_id = hashlib.sha256(smf.encode()).hexdigest()
            snap_work.rename(data / "snapshots" / snap_id)

            (data / "record").write_text(
                f"OC1|active|{'1' * 32}|{pkg_id}|{snap_id}|{snap_id}|-|-|-|3|-|-|-\n"
            )
            (data / "record").chmod(0o600)
            (ram / "selected").write_text(snap_id + "\n")
            (ram / "selected").chmod(0o600)

            base_mounts = (
                "rootfs / rootfs rw 0 0\n"
                "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
                "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
            )
            mounts_p = root / "proc/self/mounts"
            env = {
                **os.environ,
                "OC_HOST_ROOT": str(root),
                "OC_HOST_NONROOT": "1",
                "OC_HOST_SKIP_FW_GUARD": "1",
                "OC_HOST_WIRELESS_FILE": str(root / "no-wireless"),
            }

            def export_diag():
                invoked.unlink(missing_ok=True)
                proc = subprocess.run(
                    [str(api_bin), "--handle", str(sess), snap_id, "export", "diag", "-", "-"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    env=env,
                )
                return proc, json.loads(proc.stdout)

            # 0 vfat mounts -> usb_not_found without invoking install.
            mounts_p.write_text(base_mounts)
            p, r = export_diag()
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(r["error"], "usb_not_found")
            self.assertFalse(invoked.exists())

            # 2 vfat mounts, 0 triggers -> multiple_usb_volumes.
            dual_mounts = (
                base_mounts
                + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
                + "/dev/sdb1 /tmp/mnt/sdb1 vfat ro,noatime 0 0\n"
            )
            mounts_p.write_text(dual_mounts)
            p, r = export_diag()
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(r["error"], "multiple_usb_volumes")
            self.assertFalse(invoked.exists())

            # 2 vfat mounts, symlink or directory open-connect-log -> still multiple_usb_volumes.
            outside = root / "outside-trig"
            outside.write_text("")
            (vol2 / "open-connect-log").symlink_to(outside)
            p, r = export_diag()
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(r["error"], "multiple_usb_volumes")
            self.assertFalse(invoked.exists())
            (vol2 / "open-connect-log").unlink()

            (vol2 / "open-connect-log").mkdir()
            p, r = export_diag()
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(r["error"], "multiple_usb_volumes")
            self.assertFalse(invoked.exists())
            (vol2 / "open-connect-log").rmdir()

            # 2 vfat mounts, unique regular open-connect-log -> passes pre-check and invokes install.
            (vol2 / "open-connect-log").write_text("")
            p, r = export_diag()
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            self.assertTrue(r["ok"])
            self.assertEqual(invoked.read_text().strip(), "--write-diag manual")

            # 2 vfat mounts, both carrying regular open-connect-log -> multiple_usb_volumes.
            (vol1 / "open-connect-log").write_text("")
            p, r = export_diag()
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(r["error"], "multiple_usb_volumes")
            self.assertFalse(invoked.exists())

            # Single vfat mount without trigger -> passes pre-check and invokes install.
            (vol1 / "open-connect-log").unlink()
            mounts_p.write_text(base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n")
            p, r = export_diag()
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            self.assertTrue(r["ok"])
            self.assertEqual(invoked.read_text().strip(), "--write-diag manual")

    def test_aa_transport_endpoint(self):
        """Verify lock-free aa|transport|-|- endpoint auth, gating, parsing, and fail-closed checks (#392)."""
        api = host_api()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram = root / "tmp/open-connect"
            sess = ram / "sessions/session-tr0001"
            usb_sess = ram / "sessions/session-usbtr1"
            feat = ram / "feature"
            for d in (sess, usb_sess, feat):
                d.mkdir(parents=True, mode=0o700)
            ram.chmod(0o700)
            (ram / "sessions").chmod(0o700)
            tok = "a" * 32
            (sess / "token").write_text(tok + "\n")
            (usb_sess / "token").write_text(tok + "\n")
            (ram / "runtime").symlink_to(sess)
            (ram / "usb-runtime").symlink_to(usb_sess)
            (feat / "aa-wireless.on").write_text("")
            env = {
                **os.environ,
                "OC_HOST_ROOT": str(root),
                "OC_HOST_NONROOT": "1",
            }

            def post_raw(tok_path, body):
                req = (
                    f"POST /control HTTP/1.0\r\nContent-Type: text/plain\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n{body}"
                ).encode()
                r = subprocess.run(
                    [str(api), str(tok_path)],
                    input=req,
                    capture_output=True,
                    env=env,
                    timeout=5,
                )
                head, _, raw_body = r.stdout.partition(b"\r\n\r\n")
                return r.returncode, head.decode(), json.loads(raw_body.decode())

            unknown_resp = {"ok": True, "transport": "unknown", "active": False, "gen": 0}
            tr_path = ram / "aa-transport"

            # 1. Wrong token -> 403 Forbidden.
            rc, head, data = post_raw(sess / "token", f"{'b' * 32}|-|aa|transport|-|-")
            self.assertNotEqual(rc, 0)
            self.assertIn("403 Forbidden", head)
            self.assertEqual(data, {"ok": False, "error": "unauthorized"})

            # 2. Malformed args / non-dash revision -> 400 Bad Request.
            for bad_body in (
                f"{tok}|-|aa|transport|1|-",
                f"{tok}|-|aa|transport|-|1",
                f"{tok}|{'b' * 32}|aa|transport|-|-",
            ):
                rc, head, _ = post_raw(sess / "token", bad_body)
                self.assertNotEqual(rc, 0)
                self.assertIn("400 Bad Request", head)

            # 3. Missing aa-transport file -> unknown/false/0.
            rc, head, data = post_raw(sess / "token", f"{tok}|-|aa|transport|-|-")
            self.assertEqual(rc, 0)
            self.assertIn("200 OK", head)
            self.assertEqual(data, unknown_resp)

            # 4. Valid states (wired/wireless/unknown, active 0/1, u32 boundary).
            for raw_text, expected in (
                (
                    "active=1 transport=wired gen=1\n",
                    {"ok": True, "transport": "wired", "active": True, "gen": 1},
                ),
                (
                    "active=0 transport=wired gen=1\n",
                    {"ok": True, "transport": "wired", "active": False, "gen": 1},
                ),
                (
                    "active=1 transport=wireless gen=4294967295\n",
                    {"ok": True, "transport": "wireless", "active": True, "gen": 4294967295},
                ),
                (
                    "active=0 transport=unknown gen=0\n",
                    unknown_resp,
                ),
            ):
                with self.subTest(raw=raw_text):
                    tr_path.write_text(raw_text)
                    rc, _, data = post_raw(sess / "token", f"{tok}|-|aa|transport|-|-")
                    self.assertEqual(rc, 0)
                    self.assertEqual(data, expected)

            # 5. Closed session, missing aa-wireless.on, and USB session are refused.
            (sess / "closed").write_text("1\n")
            rc, _, data = post_raw(sess / "token", f"{tok}|-|aa|transport|-|-")
            self.assertEqual(rc, 0)
            self.assertEqual(data, {"ok": False, "error": "invalid_request"})
            (sess / "closed").unlink()

            (feat / "aa-wireless.on").unlink()
            rc, _, data = post_raw(sess / "token", f"{tok}|-|aa|transport|-|-")
            self.assertEqual(rc, 0)
            self.assertEqual(data, {"ok": False, "error": "invalid_request"})

            # Symlinked aa-wireless.on is also refused.
            fake_flag = root / "fake-aa-wireless.on"
            fake_flag.write_text("")
            (feat / "aa-wireless.on").symlink_to(fake_flag)
            rc, _, data = post_raw(sess / "token", f"{tok}|-|aa|transport|-|-")
            self.assertEqual(rc, 0)
            self.assertEqual(data, {"ok": False, "error": "invalid_request"})
            (feat / "aa-wireless.on").unlink()
            (feat / "aa-wireless.on").write_text("")

            rc, _, data = post_raw(usb_sess / "token", f"{tok}|-|aa|transport|-|-")
            self.assertEqual(rc, 0)
            self.assertEqual(data, {"ok": False, "error": "invalid_request"})

            # 6. Symlink, directory, and FIFO fail closed without blocking.
            tr_path.unlink()
            real_target = root / "real-tr"
            real_target.write_text("active=1 transport=wireless gen=9\n")
            tr_path.symlink_to(real_target)
            rc, _, data = post_raw(sess / "token", f"{tok}|-|aa|transport|-|-")
            self.assertEqual(rc, 0)
            self.assertEqual(data, unknown_resp)
            tr_path.unlink()

            tr_path.mkdir()
            rc, _, data = post_raw(sess / "token", f"{tok}|-|aa|transport|-|-")
            self.assertEqual(rc, 0)
            self.assertEqual(data, unknown_resp)
            tr_path.rmdir()

            os.mkfifo(tr_path)
            rc, _, data = post_raw(sess / "token", f"{tok}|-|aa|transport|-|-")
            self.assertEqual(rc, 0)
            self.assertEqual(data, unknown_resp)
            tr_path.unlink()

            # 7. Malformed, truncated, oversized (exact 127/128 B boundary), NUL-containing,
            #    empty gen, u64 overflow, or extra-token contents -> unknown.
            for bad_bytes in (
                b"",
                b"active=1 transport=wired gen=1",
                b"active=1 transport=wired gen=1\nextra\n",
                b"active=2 transport=wired gen=1\n",
                b"active=1 transport=bt gen=1\n",
                b"active=1 transport=wired gen=\n",
                b"active=1 transport=wired gen=01\n",
                b"active=1 transport=wired gen=4294967296\n",
                b"active=1 transport=wired gen=18446744073709551616\n",
                b"active=1 transport=wired gen=1 extra\n",
                b"active=1 transport=wired gen=\x001\n",
                (b"active=1 transport=wired gen=" + b"1" * 97 + b"\n"),  # 127 bytes
                (b"active=1 transport=wired gen=" + b"1" * 98 + b"\n"),  # 128 bytes
            ):
                with self.subTest(bad=bad_bytes):
                    tr_path.write_bytes(bad_bytes)
                    rc, _, data = post_raw(sess / "token", f"{tok}|-|aa|transport|-|-")
                    self.assertEqual(rc, 0)
                    self.assertEqual(data, unknown_resp)
