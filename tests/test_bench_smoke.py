"""Offline unit tests for ``oc bench smoke`` (Issue #404)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import signal
import stat
import subprocess
import tarfile
import tempfile
import unittest
import warnings
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from open_connect import bench, smoke

BOOT1 = "11111111-1111-1111-1111-111111111111"
BOOT2 = "22222222-2222-2222-2222-222222222222"
BOOT3 = "33333333-3333-3333-3333-333333333333"
OC_BOOT2 = "44444444-4444-4444-4444-444444444444"
OC_BOOT3 = "55555555-5555-5555-5555-555555555555"

REV1 = "a" * 32
PKG_SHA = "1" * 64
BASE_SHA = "2" * 64
SNAP_SHA = "3" * 64
SNAP_FR_SHA = "4" * 64
SNAP_RESTORED_1 = "5" * 64
SNAP_RESTORED_2 = "6" * 64
SNAP_RESTORED_3 = "7" * 64
SNAP_RESTORED_4 = "8" * 64
SNAP_RESTORED_5 = "9" * 64
SNAP_RESTORED_6 = "a" * 64
SNAP_RESTORED_7 = "b" * 64
SNAP_RESTORED_8 = "c" * 64


def _make_release_zip(
    path: Path,
    *,
    version: str = "0.3.0-dev.41",
    prefix: str | None = None,
    extra_files: dict[str, bytes] | None = None,
    tamper_member: str | None = None,
    omit_required: str | None = None,
    add_symlink: bool = False,
    traversal_name: str | None = None,
) -> Path:
    root_prefix = prefix or f"open-connect-{version}-usb/open-connect"
    files: dict[str, bytes] = {
        "VERSION": f"{version}\n".encode("ascii"),
        "api": b"#!/bin/sh\n# fake api\n",
        "boot-select": b"#!/bin/sh\n# fake boot-select\n",
        "flush": b"#!/bin/sh\n# fake flush\n",
        "ignition": b"#!/bin/sh\n# fake ignition\n",
        "install": b"#!/bin/sh\n# fake install\n",
        "service.sh": b"#!/bin/sh\n# fake service\n",
        "session.sh": b"#!/bin/sh\n# fake session\n",
    }
    if extra_files:
        files.update(extra_files)
    if omit_required and omit_required in files:
        del files[omit_required]

    manifest_lines = []
    for name in sorted(files):
        digest = hashlib.sha256(files[name]).hexdigest()
        manifest_lines.append(f"{digest}  {name}\n")
    manifest_bytes = "".join(manifest_lines).encode("ascii")

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{root_prefix}/files.sha256", manifest_bytes)
        for name in sorted(files):
            data = files[name]
            if tamper_member == name:
                data = data + b"TAMPERED"
            zf.writestr(f"{root_prefix}/{name}", data)
        if add_symlink:
            zi = zipfile.ZipInfo(f"{root_prefix}/evil-link")
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, "/etc/passwd")
        if traversal_name:
            zf.writestr(traversal_name, b"bad")
    return path


def _sample_record(
    *,
    phase: str = "active",
    pkg: str = PKG_SHA,
    base: str = BASE_SHA,
    cur: str = SNAP_SHA,
    before: str = "-",
    after: str = "-",
    budget: int = 2,
    acc_off: str = "-",
    last_boot: str = OC_BOOT2,
    notice: str = "installed",
) -> str:
    return f"OC1|{phase}|{REV1}|{pkg}|{base}|{cur}|{before}|{after}|-|{budget}|{acc_off}|{last_boot}|{notice}"


def _sample_oc2_config(
    *,
    pkg: str = PKG_SHA,
    touch: str = "1",
    warning: str = "1",
    base: str = "1",
    wireless: str = "1",
    aa_touch: str = "1",
    aa_wireless: str = "1",
    prefer_wireless: str = "1",
    carplay_enhanced: str = "1",
    pandora: str = "0",
    android_auto: str = "1",
) -> str:
    return (
        "OC2\n"
        f"aa-touch={aa_touch}\n"
        f"aa-wireless={aa_wireless}\n"
        f"base={base}\n"
        "carplay-autoshow=0\n"
        f"carplay-enhanced={carplay_enhanced}\n"
        "carplay-hd=0\n"
        "hold-scroll=0\n"
        "hud-nav=0\n"
        "menu-loop=0\n"
        "metadata=755:0:0\n"
        "nvram=disable\n"
        f"package={pkg}\n"
        f"prefer-wireless={prefer_wireless}\n"
        "service-ids=android-auto,pandora\n"
        f"service.android-auto={android_auto}\n"
        f"service.pandora={pandora}\n"
        "source-order=0\n"
        f"touch={touch}\n"
        f"warning={warning}\n"
        f"wireless={wireless}\n"
    )


def _factory_clean_oc2_config(*, pkg: str = PKG_SHA) -> str:
    return _sample_oc2_config(
        pkg=pkg,
        touch="0",
        warning="0",
        base="0",
        wireless="0",
        aa_touch="0",
        aa_wireless="0",
        prefer_wireless="0",
        carplay_enhanced="0",
        pandora="1",
        android_auto="1",
    )


def _sample_core_state(
    *,
    mounts: str | None = None,
    oc_boot_id: str = OC_BOOT2,
    selected: str = SNAP_SHA,
    aa_wireless_on: str = "1",
    record: str | None = None,
    snap_sha: str = SNAP_SHA,
    boot_plan: str = "1",
    reset_count: str = "0",
    access: str = "0|0|-|755:0:0|644:0:0|12345",
    config: str | None = None,
    version: str = "0.3.0-dev.41",
    manifest_no_inst: str = "",
    irq_affinity: str = "irq55=2\nirq38=2\nirq44=2",
) -> dict[str, str]:
    if mounts is None:
        mounts = (
            "rootfs / rootfs rw 0 0\n"
            "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
            "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
        )
    return {
        "MOUNTS": mounts,
        "OC_BOOT_ID": oc_boot_id,
        "SELECTED": selected,
        "AA_WIRELESS_ON": aa_wireless_on,
        "RECORD": record if record is not None else _sample_record(),
        "SNAP_SHA256": snap_sha,
        "SNAP_BOOT_PLAN": boot_plan,
        "SNAP_RESET_COUNT": reset_count,
        "SNAP_ACCESS": access,
        "SNAP_CONFIG": config if config is not None else _sample_oc2_config(),
        "PKG_VERSION": version,
        "PKG_MANIFEST_NO_INST": manifest_no_inst,
        "IRQ_AFFINITY": irq_affinity,
    }


def _sample_maps_raw(
    *,
    include_cp: bool = True,
    include_aa: bool = True,
    include_usb: bool = True,
) -> str:
    parts = [
        "=== SO carplay_dialog ===",
        "PIDS=401",
        "MAP=b6a00000-b6a08000 r-xp 00000000 00:0c 101 /tmp/open-connect/feature/carplay-dialog.so"
        if include_cp
        else "",
        "=== SO aa ===",
        "PIDS=402",
        "MAP=b6b00000-b6b0c000 r-xp 00000000 00:0c 102 /tmp/open-connect/feature/aa.so"
        if include_aa
        else "",
        "=== SO usbmgr ===",
        "PIDS=403",
        "MAP=b6c00000-b6c06000 r-xp 00000000 00:0c 103 /tmp/open-connect/feature/usbmgr.so"
        if include_usb
        else "",
    ]
    return "\n".join(p for p in parts if p) + "\n"


def _sample_ignition_raw(
    *,
    pids: str = "210",
    exe: str = "/tmp/open-connect/ignition/ignition",
    state: str = "S",
    diag_armed: str = "0",
    fds: tuple[str, ...] = (
        "0|/dev/null|0100002",
        "3|/tmp/open-connect/ignition.lock|0100002",
    ),
) -> str:
    lines = [
        f"PIDS={pids}",
        f"DIAG_ARMED={diag_armed}",
        "KBD_TARGET=/dev/input/event1",
        f"EXE={exe}",
        f"STATE={state}",
        *(f"FD={fd}" for fd in fds),
        "OTHER_EVENT1=350:L_devices",
    ]
    return "\n".join(lines) + "\n"


_OPENSSH_WARN_STDERR = (
    b"** WARNING: connection is not using a post-quantum key exchange algorithm.\n"
    b"28440170513136103\n"
)


def _sample_diag_body() -> bytes:
    return (
        "=== SYSTEM ===\n"
        "irq55_affinity=2\n"
        "=== NETWORK ===\n"
        "--- net_dev ---\n"
        "=== HUD / DEVMGR ===\n"
        "hud_nav_flag=0\n"
        "=== DMESG (tail) ===\n"
        "[0.000] ok\n"
    ).encode("utf-8")


def _sample_diag_envelope(
    rc: int = 0,
    out: bytes | None = None,
    err: bytes = b"",
) -> bytes:
    out_b = _sample_diag_body() if out is None else out
    header = f"OC_SMOKE_DIAG_V1 rc={rc} out={len(out_b)} err={len(err)}\n".encode("ascii")
    return header + out_b + err


def _sample_wcp_raw(
    *,
    associated: bool = True,
    pid: str | None = "401",
    dt: float = 6.0,
    t0_vol: int = 1000,
    t1_vol: int = 1120,
    t0_nonvol: int = 10,
    t1_nonvol: int = 12,
) -> str:
    lines = ["=== WCP_STA ==="]
    if associated:
        lines.append("Station aa:bb:cc:dd:ee:ff (on wlan0)")
        lines.append("\tsignal: -35 dBm")
    if pid is not None:
        lines.append(f"PID={pid}")
        lines.extend(
            [
                "=== WCP_T0 ===",
                "UPTIME=100.00 180.00",
                f"TID={pid}|comm=L_jciCARPLAY|vol=50|nonvol=1",
                f"TID=455|comm=L_jciCARPLAY|vol={t0_vol}|nonvol={t0_nonvol}",
                "=== WCP_T1 ===",
                f"UPTIME={100.0 + dt:.2f} {180.0 + dt:.2f}",
                f"TID={pid}|comm=L_jciCARPLAY|vol=56|nonvol=1",
                f"TID=455|comm=L_jciCARPLAY|vol={t1_vol}|nonvol={t1_nonvol}",
            ]
        )
    return "\n".join(lines) + "\n"


class BenchSmokeDryRunAndCliTests(unittest.TestCase):
    def test_dry_run_never_touches_hardware_locks_network_or_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            zip_path = _make_release_zip(td_path / "open-connect-0.3.0-dev.41-usb.zip")
            bundle_dir = td_path / "must-not-be-created"

            cases = [
                ["smoke", "--skip-install"],
                ["smoke", "--zip", str(zip_path), "--bundle", str(bundle_dir)],
                [
                    "smoke",
                    "--zip",
                    str(zip_path),
                    "--host",
                    "cmu-bench",
                    "--off-seconds",
                    "5",
                    "--allow-short",
                    "--factory-reset",
                    "--check-wcp",
                    "--snap-cam",
                    "--keep-acc-on",
                ],
            ]

            with (
                mock.patch.object(
                    smoke, "discover_relay_port", side_effect=AssertionError("relay probed")
                ),
                mock.patch.object(
                    smoke, "send_relay_state", side_effect=AssertionError("relay toggled")
                ),
                mock.patch.object(
                    smoke, "discover_dps150_port", side_effect=AssertionError("dps150 probed")
                ),
                mock.patch.object(smoke, "ResourceLock", side_effect=AssertionError("lock opened")),
                mock.patch.object(
                    smoke, "capture_snapshot", side_effect=AssertionError("camera opened")
                ),
                mock.patch.object(smoke, "run_ssh", side_effect=AssertionError("ssh opened")),
                mock.patch.object(
                    smoke, "run_ssh_bytes", side_effect=AssertionError("ssh_bytes opened")
                ),
                mock.patch.object(
                    smoke, "run_ssh_stdin", side_effect=AssertionError("ssh_stdin opened")
                ),
                mock.patch.object(
                    smoke, "sync_time_once", side_effect=AssertionError("sync_time called")
                ),
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError("Popen called")),
                mock.patch.object(subprocess, "run", side_effect=AssertionError("run called")),
            ):
                for argv in cases:
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = bench.main(argv)
                    self.assertEqual(rc, 0, msg=f"argv={argv}")
                    doc = json.loads(buf.getvalue())
                    self.assertEqual(doc["outcome"], "dry_run_not_executed")
                    self.assertFalse(doc["live"])
                    self.assertFalse(doc["opens_ssh"])
                    self.assertFalse(doc["opens_acc_relay"])
                    self.assertFalse(doc["opens_dps150"])
                    self.assertFalse(doc["opens_camera"])
                    self.assertFalse(doc["modifies_device"])
                    if "--zip" in argv:
                        self.assertEqual(doc["zip_summary"]["version"], "0.3.0-dev.41")
                        self.assertEqual(doc["zip_summary"]["file_count"], 8)
            self.assertFalse(bundle_dir.exists())

    def test_cli_validation_rejects_bad_flags_and_missing_requirements(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            zip_path = _make_release_zip(td_path / "rel.zip")
            non_empty = td_path / "nonempty"
            non_empty.mkdir()
            (non_empty / "existing.txt").write_text("x", encoding="utf-8")
            reg_file = td_path / "file.txt"
            reg_file.write_text("x", encoding="utf-8")
            sym_bundle = td_path / "sym-bundle"
            sym_target = td_path / "empty-dir"
            sym_target.mkdir()
            sym_bundle.symlink_to(sym_target)
            broken_sym_bundle = td_path / "broken-sym-bundle"
            broken_sym_bundle.symlink_to(td_path / "nonexistent-target")

            bad_cases = [
                ["smoke"],  # missing --zip and --skip-install
                ["smoke", "--zip", str(zip_path), "--skip-install"],  # mutually exclusive
                ["smoke", "--skip-install", "--host", "-oProxyCommand=evil"],
                ["smoke", "--skip-install", "--ssh-config", str(td_path / "missing.conf")],
                ["smoke", "--skip-install", "--off-seconds", "10"],  # < 15 without --allow-short
                ["smoke", "--skip-install", "--off-seconds", "0"],
                ["smoke", "--skip-install", "--boot-timeout", "0"],
                ["smoke", "--skip-install", "--wcp-seconds", "0"],
                ["smoke", "--skip-install", "--wcp-max-hz", "0"],
                ["smoke", "--zip", str(td_path / "missing.zip")],
                ["smoke", "--skip-install", "--live"],  # missing --bundle
                ["smoke", "--zip", str(zip_path), "--live", "--bundle", str(non_empty)],
                ["smoke", "--zip", str(zip_path), "--live", "--bundle", str(reg_file)],
                ["smoke", "--zip", str(zip_path), "--live", "--bundle", str(sym_bundle)],
                ["smoke", "--zip", str(zip_path), "--live", "--bundle", str(broken_sym_bundle)],
            ]
            for argv in bad_cases:
                with self.subTest(argv=argv), redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        bench.main(argv)
                    self.assertNotEqual(cm.exception.code, 0)

    def test_ssh_config_auto_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cwd = Path(td)
            cfg = cwd / ".bench-state" / "replacement-ssh.conf"
            cfg.parent.mkdir(parents=True)
            cfg.write_text("Host cmu-bench\n", encoding="utf-8")
            old_cwd = os.getcwd()
            try:
                os.chdir(cwd)
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(["smoke", "--skip-install"])
                self.assertEqual(rc, 0)
                doc = json.loads(buf.getvalue())
                self.assertEqual(Path(doc["ssh_config"]).resolve(), cfg.resolve())
            finally:
                os.chdir(old_cwd)


class BenchSmokeZipAndStagingTests(unittest.TestCase):
    def test_inspect_release_zip_valid_and_tar_staging(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            zpath = _make_release_zip(Path(td) / "open-connect-0.3.0-dev.41-usb.zip")
            payload = smoke.inspect_release_zip(zpath)
            self.assertEqual(payload.version, "0.3.0-dev.41")
            self.assertEqual(len(payload.files), 8)
            self.assertRegex(payload.manifest_sha256, smoke.HEX64_RE)

            tar_bytes = smoke.build_staging_tar(payload)
            with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
                members = {m.name: m for m in tf.getmembers()}
                self.assertEqual(set(members), {"files.sha256", *payload.files.keys()})
                self.assertEqual(members["install"].mode, 0o700)
                self.assertEqual(members["api"].mode, 0o700)
                self.assertEqual(members["files.sha256"].mode, 0o600)
                self.assertEqual(members["session.sh"].mode, 0o600)

            script = smoke.build_stage_install_script(payload.manifest_sha256)
            self.assertIn(payload.manifest_sha256, script)
            self.assertIn('tar -xf - -C "$work"', script)
            self.assertIn("trap cleanup EXIT", script)
            self.assertIn('"$work/boot-select" gc /', script)
            # Validate POSIX shell syntax of generated remote staging script offline
            sh_chk = subprocess.run(
                ["/bin/sh", "-n"],
                input=script,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(sh_chk.returncode, 0, msg=sh_chk.stderr)

    def test_inspect_release_zip_rejects_duplicates_multi_manifest_special_types_and_spoofed_size(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            # Duplicate zip entry
            z_dup = td_path / "dup.zip"
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(z_dup, "w") as zf:
                    zf.writestr("open-connect/VERSION", b"0.3.0\n")
                    zf.writestr("open-connect/VERSION", b"0.3.0\n")
            with self.assertRaises(smoke.SmokeError) as ctx:
                smoke.inspect_release_zip(z_dup)
            self.assertIn("duplicate zip entry", str(ctx.exception))

            # Multiple files.sha256 manifests
            z_multi = td_path / "multi.zip"
            with zipfile.ZipFile(z_multi, "w") as zf:
                zf.writestr("a/open-connect/files.sha256", b"")
                zf.writestr("b/open-connect/files.sha256", b"")
            with self.assertRaises(smoke.SmokeError) as ctx:
                smoke.inspect_release_zip(z_multi)
            self.assertIn("expected exactly one", str(ctx.exception))

            # Unsupported external_attr file type (FIFO)
            z_fifo = _make_release_zip(td_path / "fifo.zip")
            with zipfile.ZipFile(z_fifo, "a") as zf:
                zi = zipfile.ZipInfo("open-connect-0.3.0-dev.41-usb/open-connect/pipe")
                zi.external_attr = (stat.S_IFIFO | 0o600) << 16
                zf.writestr(zi, b"")
            with self.assertRaises(smoke.SmokeError) as ctx:
                smoke.inspect_release_zip(z_fifo)
            self.assertIn("unsupported zip member file type", str(ctx.exception))

            # Spoofed oversized zip member (central-directory file_size lied smaller than stream)
            z_spoof = _make_release_zip(
                td_path / "spoof.zip",
                extra_files={"big.bin": b"A" * 2048},
            )
            with mock.patch.object(smoke, "MAX_MEMBER_BYTES", 1024):
                # First verify normal header size check rejects it
                with self.assertRaises(smoke.SmokeError) as ctx:
                    smoke.inspect_release_zip(z_spoof)
                self.assertIn("exceeds 1024 byte limit", str(ctx.exception))

                # Spoofing info.file_size smaller than actual deflated member fails cleanly as SmokeError
                orig_infolist = zipfile.ZipFile.infolist

                def _spoofed_infolist(zf_self):
                    infos = orig_infolist(zf_self)
                    for inf in infos:
                        if inf.filename.endswith("/big.bin"):
                            inf.file_size = 10
                    return infos

                with mock.patch.object(zipfile.ZipFile, "infolist", _spoofed_infolist):
                    with self.assertRaises(smoke.SmokeError):
                        smoke.inspect_release_zip(z_spoof)

                # And if a decompressed stream yields > MAX_MEMBER_BYTES despite small file_size,
                # the streaming read cap catches it directly!
                orig_open = zipfile.ZipFile.open

                def _oversized_stream_open(zf_self, name, mode="r", *a, **kw):
                    if isinstance(name, zipfile.ZipInfo) and name.filename.endswith("/big.bin"):
                        return io.BytesIO(b"A" * 2048)
                    return orig_open(zf_self, name, mode, *a, **kw)

                with (
                    mock.patch.object(zipfile.ZipFile, "infolist", _spoofed_infolist),
                    mock.patch.object(zipfile.ZipFile, "open", _oversized_stream_open),
                ):
                    with self.assertRaises(smoke.SmokeError) as ctx:
                        smoke.inspect_release_zip(z_spoof)
                self.assertIn("decompressed stream exceeds 1024 byte limit", str(ctx.exception))

    def test_inspect_release_zip_rejects_tampering_symlinks_traversal_and_missing_files(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            # Tampered member SHA-256
            z_tamper = _make_release_zip(td_path / "tamper.zip", tamper_member="install")
            with self.assertRaises(smoke.SmokeError) as ctx:
                smoke.inspect_release_zip(z_tamper)
            self.assertIn("SHA-256 mismatch", str(ctx.exception))

            # Symlink inside zip
            z_sym = _make_release_zip(td_path / "sym.zip", add_symlink=True)
            with self.assertRaises(smoke.SmokeError) as ctx:
                smoke.inspect_release_zip(z_sym)
            self.assertIn("symlink", str(ctx.exception))

            # Path traversal inside zip
            z_trav = _make_release_zip(td_path / "trav.zip", traversal_name="../evil.sh")
            with self.assertRaises(smoke.SmokeError) as ctx:
                smoke.inspect_release_zip(z_trav)
            self.assertIn("traversal", str(ctx.exception))

            # Missing required binary
            z_miss = _make_release_zip(td_path / "miss.zip", omit_required="install")
            with self.assertRaises(smoke.SmokeError) as ctx:
                smoke.inspect_release_zip(z_miss)
            self.assertIn("missing required", str(ctx.exception))

            # Bad zip archive returns JSON error exit 1 in CLI dry-run too
            bad_zip = td_path / "corrupt.zip"
            bad_zip.write_bytes(b"not a zip file")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = bench.main(["smoke", "--zip", str(bad_zip)])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(buf.getvalue())["outcome"], "error")

    def test_stage_and_install_zip_verifies_post_install_record(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            zpath = _make_release_zip(Path(td) / "rel.zip")
            payload = smoke.inspect_release_zip(zpath)
            rec_after = _sample_record(budget=3, last_boot="-", notice="installed")

            with mock.patch.object(
                smoke,
                "run_ssh_stdin",
                return_value=(
                    0,
                    f"=== GC_AFTER_INSTALL ===\nGC_RC=0\n=== RECORD_AFTER_INSTALL ===\n{rec_after}\n",
                    "",
                ),
            ) as m_stdin:
                res = smoke.stage_and_install_zip("cmu-bench", None, payload)
            self.assertTrue(res["ok"])
            self.assertTrue(res["gc_ran"])
            self.assertEqual(res["gc_rc"], 0)
            self.assertTrue(res["gc_ok"])
            self.assertEqual(res["record_after_install"]["budget"], 3)
            m_stdin.assert_called_once()

            # Reject budget != 3 after install
            bad_rec = _sample_record(budget=2, last_boot="-", notice="installed")
            with mock.patch.object(
                smoke,
                "run_ssh_stdin",
                return_value=(0, f"=== RECORD_AFTER_INSTALL ===\n{bad_rec}\n", ""),
            ):
                with self.assertRaises(smoke.SmokeError):
                    smoke.stage_and_install_zip("cmu-bench", None, payload)

            # Reject non-zero exit code
            with mock.patch.object(smoke, "run_ssh_stdin", return_value=(1, "state_changed\n", "")):
                with self.assertRaises(smoke.SmokeError):
                    smoke.stage_and_install_zip("cmu-bench", None, payload)


class BenchSmokeParserTests(unittest.TestCase):
    def test_record_and_oc2_config_parsers(self) -> None:
        rec = smoke.parse_oc_record(_sample_record(budget=2))
        self.assertEqual(rec["phase"], "active")
        self.assertTrue(rec["settled"])
        self.assertEqual(rec["budget"], 2)

        for bad in (
            "",
            "OC2|active|" + REV1 + "|" + "|".join([PKG_SHA] * 3) + "|-|-|-|2|-|-|-",
            f"OC1|active|{REV1}|{PKG_SHA}|{BASE_SHA}|{SNAP_SHA}|-|-|-{'|4|-|-|-'}",
            f"OC1|active|{REV1}|{PKG_SHA}|{BASE_SHA}|{SNAP_SHA}|{BASE_SHA}|-|-|2|-|-|-",
            f"OC1|bogus|{REV1}|{PKG_SHA}|{BASE_SHA}|{SNAP_SHA}|-|-|-|2|-|-|-",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(smoke.SmokeError):
                    smoke.parse_oc_record(bad)

        cfg = smoke.parse_oc2_config(_sample_oc2_config())
        self.assertEqual(cfg["wireless"], "1")
        self.assertEqual(cfg["service.pandora"], "0")
        with self.assertRaises(smoke.SmokeError):
            smoke.parse_oc2_config("not-oc2\npackage=x\n")

        # S5: missing service-ids, '=' in value, invalid domains, unknown keys must fail
        no_svc_ids = "\n".join(
            ln for ln in _sample_oc2_config().splitlines() if not ln.startswith("service-ids=")
        )
        for bad_cfg in (
            no_svc_ids,
            _sample_oc2_config().replace("nvram=disable", "nvram=dis=able"),
            _sample_oc2_config(touch="4"),
            _sample_oc2_config(prefer_wireless="3"),
            _sample_oc2_config().replace("nvram=disable", "nvram=bogus"),
            _sample_oc2_config().replace("metadata=755:0:0", "metadata=999:0:0"),
            _sample_oc2_config() + "unknown-key=1\n",
            _sample_oc2_config().replace("service.pandora=0", "service.pandora=2"),
        ):
            with self.subTest(bad_cfg=bad_cfg[:80]):
                with self.assertRaises(smoke.SmokeError):
                    smoke.parse_oc2_config(bad_cfg)

    def test_rootfs_mounts_parser(self) -> None:
        good = (
            "rootfs / rootfs rw 0 0\n"
            "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
            "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
        )
        res = smoke.parse_rootfs_mounts(good)
        self.assertTrue(res["ok"])
        self.assertTrue(res["rootfs_ro_verified"])
        self.assertTrue(res["data_persist_rw"])

        # Writable rootfs MUST fail
        bad_rw = (
            "rootfs / rootfs rw 0 0\n"
            "/dev/ffx01p1 / relfs rw,noatime 0 0\n"
            "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
        )
        self.assertFalse(smoke.parse_rootfs_mounts(bad_rw)["ok"])

        # Extra stacked mount on '/' MUST fail (S1 / S8 #6)
        bad_stacked = good + "tmpfs / tmpfs rw 0 0\n"
        res_stacked = smoke.parse_rootfs_mounts(bad_stacked)
        self.assertFalse(res_stacked["ok"])
        self.assertFalse(res_stacked["rootfs_ro_verified"])
        self.assertEqual(res_stacked["unexpected_root_mounts"], ["tmpfs tmpfs rw"])

        # Duplicate rootfs / or rootfs / after /dev/ffx01p1 MUST fail
        bad_dup_rootfs = good + "rootfs / rootfs rw 0 0\n"
        self.assertFalse(smoke.parse_rootfs_mounts(bad_dup_rootfs)["ok"])

        # Read-only /tmp/mnt/data_persist MUST fail (S1 / S8 #6)
        bad_dp_ro = (
            "rootfs / rootfs rw 0 0\n"
            "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
            "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs ro,noatime 0 0\n"
        )
        res_dp_ro = smoke.parse_rootfs_mounts(bad_dp_ro)
        self.assertFalse(res_dp_ro["ok"])
        self.assertFalse(res_dp_ro["data_persist_rw"])

        # Wrong device on /tmp/mnt/data_persist MUST fail
        bad_dp_dev = (
            "rootfs / rootfs rw 0 0\n"
            "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
            "/dev/mmcblk0p9 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
        )
        self.assertFalse(smoke.parse_rootfs_mounts(bad_dp_dev)["ok"])

        # Missing /tmp/mnt/data_persist MUST fail
        bad_dp_missing = "rootfs / rootfs rw 0 0\n/dev/ffx01p1 / relfs ro,noatime 0 0\n"
        self.assertFalse(smoke.parse_rootfs_mounts(bad_dp_missing)["ok"])

        # Unexpected mount under /tmp/open-connect MUST fail
        bad_oc_mnt = good + "tmpfs /tmp/open-connect/feature tmpfs rw 0 0\n"
        res_bad = smoke.parse_rootfs_mounts(bad_oc_mnt)
        self.assertFalse(res_bad["ok"])
        self.assertEqual(res_bad["unexpected_oc_mounts"], ["/tmp/open-connect/feature"])

    def test_irq_affinity_parser(self) -> None:
        self.assertTrue(smoke.parse_irq_affinity("irq55=2\nirq38=2\nirq44=2\n")["ok"])
        self.assertTrue(smoke.parse_irq_affinity("02\n")["ok"])
        fail = smoke.parse_irq_affinity("irq55=3\nirq38=2\n")
        self.assertFalse(fail["ok"])
        self.assertEqual(fail["irq55_mask"], 3)
        skipped = smoke.parse_irq_affinity("irq55=3\n", required=False)
        self.assertTrue(skipped["ok"])
        self.assertEqual(skipped["status"], "skipped")

    def test_mapped_sos_parser_and_config_gating(self) -> None:
        cfg_all = smoke.parse_oc2_config(_sample_oc2_config(prefer_wireless="1"))
        res_ok = smoke.parse_mapped_sos(_sample_maps_raw(), config=cfg_all)
        self.assertTrue(res_ok["ok"])
        self.assertTrue(all(v["status"] == "pass" for v in res_ok["shims"].values()))

        # Missing usbmgr.so fails when prefer-wireless=1
        res_fail = smoke.parse_mapped_sos(_sample_maps_raw(include_usb=False), config=cfg_all)
        self.assertFalse(res_fail["ok"])
        self.assertEqual(res_fail["shims"]["usbmgr"]["status"], "fail")

        # Missing usbmgr.so is skipped when prefer-wireless=0
        cfg_no_pw = smoke.parse_oc2_config(_sample_oc2_config(prefer_wireless="0"))
        res_skip = smoke.parse_mapped_sos(_sample_maps_raw(include_usb=False), config=cfg_no_pw)
        self.assertTrue(res_skip["ok"])
        self.assertEqual(res_skip["shims"]["usbmgr"]["status"], "skipped")

        # (deleted) mapping or substring spoof MUST fail
        deleted_raw = (
            "=== SO carplay_dialog ===\nPIDS=401\n"
            "MAP=b6a00000-b6a08000 r-xp 00000000 00:0c 101 /tmp/open-connect/feature/carplay-dialog.so (deleted)\n"
            "=== SO aa ===\nPIDS=402\n"
            "MAP=b6b00000-b6b0c000 r-xp 00000000 00:0c 102 /tmp/open-connect/feature/aa.so.bak\n"
            "=== SO usbmgr ===\nPIDS=403\n"
            "MAP=b6c00000-b6c06000 r-xp 00000000 00:0c 103 /tmp/open-connect/feature/usbmgr.so\n"
        )
        res_del = smoke.parse_mapped_sos(deleted_raw, config=cfg_all)
        self.assertFalse(res_del["ok"])
        self.assertFalse(res_del["shims"]["carplay_dialog"]["mapped"])
        self.assertFalse(res_del["shims"]["aa"]["mapped"])

    def test_ignition_status_parser(self) -> None:
        ok = smoke.parse_ignition_status(_sample_ignition_raw())
        self.assertTrue(ok["ok"])
        self.assertTrue(ok["no_eviocgrab_on_event1"])
        self.assertEqual(ok["evdev_fds_open"], [])

        # Unexpected event1 open when unarmed MUST fail
        bad_unarmed = smoke.parse_ignition_status(
            _sample_ignition_raw(
                diag_armed="0",
                fds=(
                    "3|/tmp/open-connect/ignition.lock|0100002",
                    "4|/dev/input/event1|0100000",
                ),
            )
        )
        self.assertFalse(bad_unarmed["ok"])
        self.assertIn("diag-armed=0", bad_unarmed["reason"])

        # Armed passive read-only fd passes with evdev_readonly_verified=True,
        # but MUST report no_eviocgrab_on_event1=False since evdev fd is open (B6 / S8 #5).
        ok_armed = smoke.parse_ignition_status(
            _sample_ignition_raw(
                diag_armed="1",
                fds=(
                    "3|/tmp/open-connect/ignition.lock|0100002",
                    "4|/dev/input/event1|0100000",
                ),
            )
        )
        self.assertTrue(ok_armed["ok"])
        self.assertFalse(ok_armed["no_eviocgrab_on_event1"])
        self.assertTrue(ok_armed["evdev_readonly_verified"])

        # Armed with empty or unparseable fdinfo flags MUST fail closed (B6 / S8 #5).
        for bad_flags in ("", "not-octal", "999"):
            with self.subTest(bad_flags=bad_flags):
                bad_missing = smoke.parse_ignition_status(
                    _sample_ignition_raw(
                        diag_armed="1",
                        fds=(
                            "3|/tmp/open-connect/ignition.lock|0100002",
                            f"4|/dev/input/event1|{bad_flags}",
                        ),
                    )
                )
                self.assertFalse(bad_missing["ok"])
                self.assertFalse(bad_missing["no_eviocgrab_on_event1"])
                self.assertFalse(bad_missing["evdev_readonly_verified"])
                self.assertIn("fdinfo flags", bad_missing["reason"])

        bad_rw_armed = smoke.parse_ignition_status(
            _sample_ignition_raw(
                diag_armed="1",
                fds=(
                    "3|/tmp/open-connect/ignition.lock|0100002",
                    "4|/dev/input/event1|0100002",
                ),
            )
        )
        self.assertFalse(bad_rw_armed["ok"])
        self.assertFalse(bad_rw_armed["evdev_readonly_verified"])
        self.assertIn("non-readonly", bad_rw_armed["reason"])

        # Healthy state allowlist R/S/D; stopped/dead/zombie/empty MUST fail (B6)
        for good_st in ("R", "S", "D"):
            self.assertTrue(smoke.parse_ignition_status(_sample_ignition_raw(state=good_st))["ok"])
        for bad_st in ("", "Z", "X", "T", "t", "x"):
            with self.subTest(bad_st=bad_st):
                self.assertFalse(
                    smoke.parse_ignition_status(_sample_ignition_raw(state=bad_st))["ok"]
                )

        # Missing or wrong exe ignition MUST fail
        self.assertFalse(smoke.parse_ignition_status(_sample_ignition_raw(pids=""))["ok"])
        self.assertFalse(smoke.parse_ignition_status(_sample_ignition_raw(exe="/bin/sh"))["ok"])

    def test_control_response_parser(self) -> None:
        raw_ok = (
            "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n"
            '{"ok":true,"transport":"unknown","active":false,"gen":0}\n'
        )
        res = smoke.parse_control_response(raw_ok, aa_wireless_enabled=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["response"]["transport"], "unknown")

        raw_gated = (
            "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n"
            '{"ok":false,"error":"invalid_request"}\n'
        )
        self.assertTrue(smoke.parse_control_response(raw_gated, aa_wireless_enabled=False)["ok"])
        self.assertFalse(smoke.parse_control_response(raw_gated, aa_wireless_enabled=True)["ok"])

        raw_403 = 'HTTP/1.0 403 Forbidden\r\n\r\n{"ok":false,"error":"unauthorized"}\n'
        self.assertFalse(smoke.parse_control_response(raw_403, aa_wireless_enabled=True)["ok"])

        raw_bad_json = "HTTP/1.0 200 OK\r\n\r\nnot-json\n"
        self.assertFalse(smoke.parse_control_response(raw_bad_json, aa_wireless_enabled=True)["ok"])

        # B5 / S8 #4: evaluate_control_aa_transport derives expectation from active_config
        # and fails when aa-wireless=1 in config but AA_WIRELESS_ON=0 (no circular false-pass).
        cfg_wl_on = smoke.parse_oc2_config(_sample_oc2_config(aa_wireless="1", android_auto="1"))
        res_mismatch = smoke.evaluate_control_aa_transport(cfg_wl_on, "0", 0, raw_gated, "")
        self.assertFalse(res_mismatch["ok"])
        self.assertTrue(res_mismatch["aa_wireless_enabled"])
        self.assertFalse(res_mismatch["runtime_marker_aa_wireless_on"])
        self.assertIn("disagrees with active OC2 config", res_mismatch["reason"])

        # Even if API returned ok, disagreeing runtime marker MUST fail
        res_marker_only = smoke.evaluate_control_aa_transport(cfg_wl_on, "0", 0, raw_ok, "")
        self.assertFalse(res_marker_only["ok"])
        self.assertIn("disagrees with active OC2 config", res_marker_only["reason"])

        # Fail closed when active_config is None
        res_no_cfg = smoke.evaluate_control_aa_transport(None, "1", 0, raw_ok, "")
        self.assertFalse(res_no_cfg["ok"])
        self.assertIn("valid active OC2 config", res_no_cfg["reason"])

    def test_diag_body_parser(self) -> None:
        good = smoke.parse_diag_body_result(0, _sample_diag_body(), b"")
        self.assertTrue(good["ok"])
        self.assertEqual(good["diag_rc"], 0)
        self.assertEqual(good["err_bytes"], 0)

        self.assertFalse(smoke.parse_diag_body_result(1, _sample_diag_body(), b"")["ok"])
        self.assertFalse(smoke.parse_diag_body_result(0, _sample_diag_body(), b"warn\n")["ok"])
        self.assertFalse(smoke.parse_diag_body_result(0, b"=== SYSTEM ===\n", b"")["ok"])

        # S7: sections must match whole lines, not embedded substrings
        embedded = (
            b"noise === SYSTEM ===\n=== NETWORK ===\n=== HUD / DEVMGR ===\n=== DMESG (tail) ===\n"
        )
        res_emb = smoke.parse_diag_body_result(0, embedded, b"")
        self.assertFalse(res_emb["ok"])
        self.assertEqual(res_emb["missing_sections"], ["=== SYSTEM ==="])

    def test_diag_body_envelope_isolates_remote_stderr_from_ssh_banner(self) -> None:
        # OpenSSH WarnWeakCrypto / Dropbear banner on SSH stderr must NOT pollute remote stderr.
        env_ok = _sample_diag_envelope(rc=0, err=b"")
        rc, out_b, err_b = smoke.parse_diag_body_envelope(0, env_ok, _OPENSSH_WARN_STDERR)
        self.assertEqual(rc, 0)
        self.assertEqual(out_b, _sample_diag_body())
        self.assertEqual(err_b, b"")
        self.assertTrue(smoke.parse_diag_body_result(rc, out_b, err_b)["ok"])

        # Real remote stderr from session.sh MUST be preserved and fail parse_diag_body_result.
        env_err = _sample_diag_envelope(rc=0, err=b"ash: bad var\n")
        rc2, out_b2, err_b2 = smoke.parse_diag_body_envelope(0, env_err, _OPENSSH_WARN_STDERR)
        self.assertEqual(rc2, 0)
        self.assertEqual(out_b2, _sample_diag_body())
        self.assertEqual(err_b2, b"ash: bad var\n")
        self.assertFalse(smoke.parse_diag_body_result(rc2, out_b2, err_b2)["ok"])

        # SSH transport failure, malformed header, or truncated/oversized body MUST raise SmokeError.
        with self.assertRaises(smoke.SmokeError):
            smoke.parse_diag_body_envelope(255, b"", b"ssh: connect refused")
        with self.assertRaises(smoke.SmokeError):
            smoke.parse_diag_body_envelope(0, b"no-newline", b"")
        with self.assertRaises(smoke.SmokeError):
            smoke.parse_diag_body_envelope(0, b"GARBAGE\nhello", b"")
        with self.assertRaises(smoke.SmokeError) as ctx_short:
            smoke.parse_diag_body_envelope(0, b"OC_SMOKE_DIAG_V1 rc=0 out=100 err=0\nshort", b"")
        self.assertIn("length mismatch", str(ctx_short.exception))
        with self.assertRaises(smoke.SmokeError) as ctx_over:
            smoke.parse_diag_body_envelope(0, b"OC_SMOKE_DIAG_V1 rc=0 out=2 err=0\noversized", b"")
        self.assertIn("length mismatch", str(ctx_over.exception))

    def test_wcp_wakeup_sample_parser(self) -> None:
        # Healthy ~20 Hz futex wait passes
        ok = smoke.parse_wcp_wakeup_sample(_sample_wcp_raw(t0_vol=1000, t1_vol=1120, dt=6.0))
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["status"], "pass")
        self.assertLess(ok["max_thread_hz"], 30.0)
        self.assertIn("station_note", ok)

        # Stock ~800 Hz usleep(1000) busy spin MUST fail
        spin = smoke.parse_wcp_wakeup_sample(_sample_wcp_raw(t0_vol=1000, t1_vol=5800, dt=6.0))
        self.assertFalse(spin["ok"])
        self.assertEqual(spin["status"], "fail")
        self.assertGreater(spin["max_thread_hz"], 750.0)

        # Too-short window (< 0.5 s) MUST fail even with 0 context switches (S5)
        short = smoke.parse_wcp_wakeup_sample(_sample_wcp_raw(t0_vol=1000, t1_vol=1000, dt=0.05))
        self.assertFalse(short["ok"])
        self.assertIn("too-short", short["reason"])

        # No associated station -> skipped cleanly (never false-pass)
        unassoc = smoke.parse_wcp_wakeup_sample(_sample_wcp_raw(associated=False))
        self.assertTrue(unassoc["ok"])
        self.assertEqual(unassoc["status"], "skipped")
        self.assertFalse(unassoc["associated"])

        # Sole associated station is active Wireless AA -> skipped cleanly (S5)
        aa_only = smoke.parse_wcp_wakeup_sample(
            _sample_wcp_raw(t0_vol=1000, t1_vol=1005, dt=6.0), aa_wireless_active=True
        )
        self.assertTrue(aa_only["ok"])
        self.assertEqual(aa_only["status"], "skipped")
        self.assertIn("Wireless Android Auto", aa_only["reason"])

        # Missing L_jciCARPLAY process -> fail
        missing = smoke.parse_wcp_wakeup_sample(_sample_wcp_raw(pid=None))
        self.assertFalse(missing["ok"])

    def test_read_and_write_factory_reset_num_directly(self) -> None:
        # Absent file (B3 / S8 #2)
        with mock.patch.object(smoke, "run_ssh", return_value=(0, "EXISTS=0\n", "")):
            res_abs = smoke._read_factory_reset_num("cmu-bench", None)
        self.assertEqual(res_abs, {"exists": False, "raw": None, "value": 0})

        # Symlink or non-regular file MUST raise SmokeError, never report absent!
        with mock.patch.object(smoke, "run_ssh", return_value=(0, "INVALID_TYPE\n", "")):
            with self.assertRaises(smoke.SmokeError) as ctx_sym:
                smoke._read_factory_reset_num("cmu-bench", None)
        self.assertIn("non-regular or symlink", str(ctx_sym.exception))

        # Valid LF, CRLF (preserved verbatim!), and bare decimal
        for raw_body, expected_val in (("2\n", 2), ("17\r\n", 17), ("0", 0)):
            with self.subTest(raw_body=raw_body):
                with mock.patch.object(
                    smoke, "run_ssh", return_value=(0, f"EXISTS=1\n{raw_body}", "")
                ):
                    got = smoke._read_factory_reset_num("cmu-bench", None)
                self.assertEqual(got, {"exists": True, "raw": raw_body, "value": expected_val})

        # Invalid whitespace, trailing blank lines, 19+ digits, non-ASCII digits, empty body MUST fail
        for bad_body in (" 2\n", "2 \n", "2\n\n", "1234567890123456789\n", "²\n", "", "abc\n"):
            with self.subTest(bad_body=bad_body):
                with mock.patch.object(
                    smoke, "run_ssh", return_value=(0, f"EXISTS=1\n{bad_body}", "")
                ):
                    with self.assertRaises(smoke.SmokeError):
                        smoke._read_factory_reset_num("cmu-bench", None)

        # _write_factory_reset_num validates exact same regex and emits EXIT trap for .oc-smoke-tmp
        written_scripts: list[str] = []

        def _cap_ssh(_h, _c, script, **_kw):
            written_scripts.append(script)
            return (0, "", "")

        with mock.patch.object(smoke, "run_ssh", side_effect=_cap_ssh):
            smoke._write_factory_reset_num("cmu-bench", None, exists=True, value_text="17\r\n")
            smoke._write_factory_reset_num("cmu-bench", None, exists=False, value_text=None)
        self.assertIn("trap 'rm -f \"$tmp\"' EXIT", written_scripts[0])
        self.assertIn("rm -f /tmp/mnt/data_persist/factoryResetNum.txt", written_scripts[1])

        for bad_val in (" 2\n", "2\n\n", "1234567890123456789\n", "²\n", ""):
            with self.subTest(bad_val=bad_val):
                with self.assertRaises(smoke.SmokeError):
                    smoke._write_factory_reset_num(
                        "cmu-bench", None, exists=True, value_text=bad_val
                    )

    def test_post_control_over_ssh_propagates_timeout_and_shell_scripts_parse(self) -> None:
        # B2 / S8 #3: timeout propagates to curl -m, nc timeout -t, and exec sleep "$http_timeout"
        captured: list[tuple[str, float]] = []

        def _cap_ssh(_h, _c, script, *, timeout=10.0, **_kw):
            captured.append((script, timeout))
            if "EXISTS=0" in script:
                return (0, "EXISTS=0\n", "")
            if "SEL=%s" in script:
                return (0, "UP=10.0 10.0\nSEL=1\nLST=1\nTOK=1\n", "")
            return (0, "HTTP/1.0 200 OK\r\n\r\n{}\n", "")

        with mock.patch.object(smoke, "run_ssh", side_effect=_cap_ssh):
            smoke._post_control_over_ssh("cmu-bench", None, "-|aa|transport|-|-", timeout=90.0)
            smoke._wait_for_oc_lock_clear("cmu-bench", None, timeout=15.0)
            smoke._fetch_core_state("cmu-bench", None)
            smoke._fetch_mapped_sos_raw("cmu-bench", None)
            smoke._fetch_ignition_raw("cmu-bench", None)
            smoke._fetch_wcp_wakeup_raw("cmu-bench", None, window_s=6.0)
            smoke._read_factory_reset_num("cmu-bench", None)
            smoke._write_factory_reset_num("cmu-bench", None, exists=True, value_text="3\n")
            smoke._write_factory_reset_num("cmu-bench", None, exists=False, value_text=None)
            smoke._wait_for_oc_listener("cmu-bench", None, timeout=5.0)

        ctl_script, ctl_timeout = captured[0]
        self.assertEqual(ctl_timeout, 90.0)
        self.assertIn("http_timeout=85;", ctl_script)
        self.assertIn('curl -sS -i -m "$http_timeout"', ctl_script)
        self.assertIn('exec sleep "$http_timeout"', ctl_script)
        self.assertIn('timeout -t "$http_timeout" nc 127.0.0.1 15555', ctl_script)
        self.assertNotIn("-m 8", ctl_script)
        self.assertNotIn("sleep 1", ctl_script)

        # Also capture _fetch_diag_body script (uses run_ssh_bytes)
        diag_scripts: list[str] = []

        def _cap_ssh_bytes(_h, _c, script, **_kw):
            diag_scripts.append(script)
            return (0, _sample_diag_envelope(), b"")

        with mock.patch.object(smoke, "run_ssh_bytes", side_effect=_cap_ssh_bytes):
            smoke._fetch_diag_body(
                "cmu-bench", None, "/tmp/mnt/data_persist/open-connect/packages/x/session.sh"
            )
        self.assertIn("mktemp -d /tmp/oc-smoke-diag-XXXXXX", diag_scripts[0])
        self.assertIn("trap 'exit 1' HUP INT TERM", diag_scripts[0])

        # Validate POSIX /bin/sh -n syntax on EVERY emitted remote shell script!
        all_scripts = (
            [s for s, _t in captured] + diag_scripts + [smoke.build_stage_install_script("a" * 64)]
        )
        for idx, script in enumerate(all_scripts):
            with self.subTest(script_idx=idx):
                chk = subprocess.run(
                    ["/bin/sh", "-n"], input=script, text=True, capture_output=True, check=False
                )
                self.assertEqual(chk.returncode, 0, msg=f"script #{idx} syntax error: {chk.stderr}")

    def test_poll_mapped_sos_retries_until_shims_map(self) -> None:
        cfg = smoke.parse_oc2_config(_sample_oc2_config(prefer_wireless="1"))
        # First call missing carplay-dialog.so, second call has all shims mapped (S3)
        with (
            mock.patch.object(
                smoke,
                "_fetch_mapped_sos_raw",
                side_effect=[_sample_maps_raw(include_cp=False), _sample_maps_raw()],
            ) as m_fetch,
            mock.patch.object(smoke.time, "sleep", return_value=None),
        ):
            res = smoke._poll_mapped_sos("cmu-bench", None, config=cfg, timeout=10.0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["poll_attempts"], 2)
        self.assertEqual(m_fetch.call_count, 2)

        # Never maps -> finishes cleanly at bounded timeout without spinning
        with (
            mock.patch.object(
                smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw(include_cp=False)
            ),
            mock.patch.object(smoke.time, "sleep", return_value=None),
        ):
            res_fail = smoke._poll_mapped_sos("cmu-bench", None, config=cfg, timeout=6.0)
        self.assertFalse(res_fail["ok"])
        self.assertGreaterEqual(res_fail["poll_attempts"], 2)

    def test_factory_reset_restore_plan_maps_service_keys_and_order(self) -> None:
        orig = smoke.parse_oc2_config(_sample_oc2_config())
        rec = smoke.parse_oc2_config(_factory_clean_oc2_config())
        plan = smoke.factory_reset_restore_plan(orig, rec)
        keys = [k for k, _cur, _want in plan]
        self.assertEqual(keys[0], "pandora")  # stripped "service." prefix, restored first
        self.assertIn("wireless", keys)
        self.assertIn("prefer-wireless", keys)
        self.assertLess(keys.index("wireless"), keys.index("prefer-wireless"))
        self.assertLess(keys.index("aa-wireless"), keys.index("prefer-wireless"))


class BenchSmokeLiveOrchestrationTests(unittest.TestCase):
    def _mock_dps_sequence(self, currents: list[float]):
        seq = list(currents)

        def _fake_sample(_port, _owner, _purpose):
            val = seq.pop(0) if seq else 0.04
            return {
                "available": True,
                "timestamp": "2026-12-04T00:00:00Z",
                "port": "/dev/cu.dps",
                "output_on": True,
                "vout_v": 12.02,
                "iout_a": val,
                "pout_w": round(12.02 * val, 3),
                "cmu_power_state": "sleep" if val < 0.15 else "active",
            }

        return _fake_sample

    def test_live_full_pass_with_zip_wcp_cam_and_guaranteed_acc_off(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            zpath = _make_release_zip(td_path / "open-connect-0.3.0-dev.41-usb.zip")
            payload = smoke.inspect_release_zip(zpath)
            bundle = td_path / "smoke-run"
            relay_calls: list[tuple[str, bool]] = []

            def _fake_relay(port: str, on: bool, **_kw) -> None:
                relay_calls.append((port, on))

            def _fake_snap(output: Path, **_kw):
                output.write_bytes(b"\xff\xd8\xff\xd9")
                return {"output": str(output), "bytes": 4, "mean_luma": 75.0, "frame_dark": False}

            core_state = _sample_core_state(
                manifest_no_inst=payload.manifest_bytes.decode("ascii").strip()
            )
            post_install_rec = _sample_record(budget=3, last_boot="-", notice="installed")
            control_ok = (
                "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n"
                '{"ok":true,"transport":"unknown","active":false,"gen":0}\n'
            )

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state", side_effect=_fake_relay),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    side_effect=self._mock_dps_sequence([0.92, 0.85, 0.40, 0.05, 0.04, 0.04, 0.90]),
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2]),
                mock.patch.object(
                    smoke,
                    "run_ssh_stdin",
                    return_value=(0, f"=== RECORD_AFTER_INSTALL ===\n{post_install_rec}\n", ""),
                ),
                mock.patch.object(
                    smoke,
                    "sync_time_once",
                    return_value={
                        "host_utc": "2026-12-04T00:00:00Z",
                        "cmu_before_utc": "1970-01-01T00:00:35Z",
                        "cmu_after_utc": "2026-12-04T00:00:00Z",
                    },
                ),
                mock.patch.object(
                    smoke,
                    "_wait_for_oc_listener",
                    return_value={"ready": True, "wait_s": 2.0, "selected": True, "listener": True},
                ),
                mock.patch.object(smoke, "_fetch_core_state", return_value=core_state),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(
                    smoke, "_post_control_over_ssh", return_value=(0, control_ok, "")
                ),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(smoke, "_fetch_wcp_wakeup_raw", return_value=_sample_wcp_raw()),
                mock.patch.object(smoke, "ResourceLock") as m_lock,
                mock.patch.object(smoke, "capture_snapshot", side_effect=_fake_snap),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(
                        [
                            "smoke",
                            "--live",
                            "--zip",
                            str(zpath),
                            "--bundle",
                            str(bundle),
                            "--check-wcp",
                            "--snap-cam",
                        ]
                    )

            self.assertEqual(rc, 0)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "passed")
            self.assertEqual(report["failed_checks"], [])
            self.assertTrue(report["acc_restored_off"])
            self.assertFalse(report["acc_left_on"])
            # Relay sequence: OFF (cold boot) -> ON (boot) -> OFF (finally cleanup)
            self.assertEqual(
                relay_calls,
                [("/dev/cu.relay", False), ("/dev/cu.relay", True), ("/dev/cu.relay", False)],
            )
            m_lock.assert_called_with("camera", owner=mock.ANY, purpose="bench smoke snap")
            self.assertTrue((bundle / "smoke-report.json").is_file())
            self.assertTrue((bundle / "diag-body.txt").is_file())
            self.assertTrue((bundle / "diag-body.err").is_file())
            self.assertEqual((bundle / "diag-body.err").read_bytes(), b"")
            self.assertTrue((bundle / "power-telemetry.json").is_file())
            self.assertTrue((bundle / "display.jpg").is_file())

    def test_guaranteed_acc_off_on_failure_and_sigterm_interrupt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            bundle = td_path / "smoke-int"
            relay_calls: list[bool] = []
            prev_handler = signal.getsignal(signal.SIGTERM)

            def _fake_relay(_port: str, on: bool, **_kw) -> None:
                relay_calls.append(on)

            def _trigger_sigterm(*_a, **_kw):
                os.kill(os.getpid(), signal.SIGTERM)
                return {}

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state", side_effect=_fake_relay),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2]),
                mock.patch.object(smoke, "sync_time_once", side_effect=_trigger_sigterm),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(["smoke", "--live", "--skip-install", "--bundle", str(bundle)])

            self.assertEqual(rc, 1)
            self.assertEqual(signal.getsignal(signal.SIGTERM), prev_handler)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "interrupted")
            self.assertIn("SIGTERM", report["error"])
            self.assertTrue(report["acc_restored_off"])
            self.assertFalse(report["acc_left_on"])
            # Must end with ACC OFF!
            self.assertEqual(relay_calls, [False, True, False])
            self.assertTrue((bundle / "smoke-report.json").is_file())

    def test_exit_code_2_and_acc_left_on_when_acc_off_cleanup_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-stuck"
            calls = 0

            def _relay_fail_on_final_off(_port: str, on: bool, **_kw) -> None:
                nonlocal calls
                calls += 1
                # Call 1: OFF (cold boot), Call 2: ON (cold boot), Call 3: OFF (finally cleanup -> fails!)
                if calls == 3 and not on:
                    raise OSError("CH340 USB relay unplugged")

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state", side_effect=_relay_fail_on_final_off),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2]),
                mock.patch.object(smoke, "sync_time_once", side_effect=RuntimeError("ssh dropped")),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(["smoke", "--live", "--skip-install", "--bundle", str(bundle)])

            self.assertEqual(rc, 2)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "unknown")
            self.assertTrue(report["acc_left_on"])
            self.assertFalse(report["acc_restored_off"])
            self.assertIn("CH340 USB relay unplugged", report["acc_cleanup_error"])
            saved = json.loads((bundle / "smoke-report.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["acc_left_on"])
            self.assertEqual(saved["outcome"], "unknown")

    def test_keep_acc_on_skips_final_acc_off(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-keep-on"
            relay_calls: list[bool] = []
            control_ok = (
                "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n"
                '{"ok":true,"transport":"wired","active":true,"gen":3}\n'
            )

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(
                    smoke,
                    "send_relay_state",
                    side_effect=lambda _p, on, **_kw: relay_calls.append(on),
                ),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2]),
                mock.patch.object(smoke, "sync_time_once", return_value={"host_utc": "now"}),
                mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                mock.patch.object(smoke, "_fetch_core_state", return_value=_sample_core_state()),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(
                    smoke, "_post_control_over_ssh", return_value=(0, control_ok, "")
                ),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(
                        [
                            "smoke",
                            "--live",
                            "--skip-install",
                            "--bundle",
                            str(bundle),
                            "--keep-acc-on",
                        ]
                    )

            self.assertEqual(rc, 0)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "passed")
            self.assertTrue(report["keep_acc_on"])
            self.assertEqual(relay_calls, [False, True])

    def test_factory_reset_stage_reconciles_and_restores_original_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-fr"
            orig_state = _sample_core_state(
                oc_boot_id=OC_BOOT2,
                selected=SNAP_SHA,
                record=_sample_record(cur=SNAP_SHA, last_boot=OC_BOOT2, notice="-"),
                snap_sha=SNAP_SHA,
                reset_count="2",
                config=_sample_oc2_config(),
            )
            reconciled_state = _sample_core_state(
                oc_boot_id=OC_BOOT3,
                selected=SNAP_FR_SHA,
                aa_wireless_on="0",
                record=_sample_record(cur=SNAP_FR_SHA, last_boot=OC_BOOT3, budget=2, notice="-"),
                snap_sha=SNAP_FR_SHA,
                reset_count="3",
                access="0|0|-|755:0:0|644:0:0|12345",
                config=_factory_clean_oc2_config(),
            )
            restored_state = _sample_core_state(
                oc_boot_id=OC_BOOT3,
                selected=SNAP_FR_SHA,
                record=_sample_record(
                    cur=SNAP_RESTORED_8, last_boot=OC_BOOT3, budget=3, notice="restart"
                ),
                snap_sha=SNAP_RESTORED_8,
                reset_count="3",
                config=_sample_oc2_config(),
            )

            fr_writes: list[tuple[bool, str | None]] = []
            fr_reads = [
                {"exists": True, "raw": "2\n", "value": 2},  # initial read
                {"exists": True, "raw": "2\n", "value": 2},  # verify after restore
            ]
            set_revs = [
                SNAP_RESTORED_1,
                SNAP_RESTORED_2,
                SNAP_RESTORED_3,
                SNAP_RESTORED_4,
                SNAP_RESTORED_5,
                SNAP_RESTORED_6,
                SNAP_RESTORED_7,
                SNAP_RESTORED_8,
                "d" * 64,
            ]
            ctl_calls: list[tuple[str, float | None]] = []

            def _fake_control(_host, _cfg, tail: str, *, timeout: float | None = None, **_kw):
                ctl_calls.append((tail, timeout))
                if tail == "-|aa|transport|-|-":
                    return (
                        0,
                        "HTTP/1.0 200 OK\r\n\r\n"
                        '{"ok":true,"transport":"unknown","active":false,"gen":0}\n',
                        "",
                    )
                next_rev = set_revs.pop(0)
                return (
                    0,
                    f'HTTP/1.0 200 OK\r\n\r\n{{"ok":true,"revision":"{next_rev}"}}\n',
                    "",
                )

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state"),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2, BOOT3]),
                mock.patch.object(smoke, "sync_time_once", return_value={"host_utc": "now"}),
                mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                mock.patch.object(
                    smoke,
                    "_fetch_core_state",
                    side_effect=[orig_state, reconciled_state, restored_state],
                ),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(smoke, "_post_control_over_ssh", side_effect=_fake_control),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(smoke, "_read_factory_reset_num", side_effect=fr_reads),
                mock.patch.object(
                    smoke,
                    "_write_factory_reset_num",
                    side_effect=lambda _h, _c, *, exists, value_text: fr_writes.append(
                        (exists, value_text)
                    ),
                ),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(
                        [
                            "smoke",
                            "--live",
                            "--skip-install",
                            "--bundle",
                            str(bundle),
                            "--factory-reset",
                        ]
                    )

            self.assertEqual(rc, 0)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "passed")
            self.assertFalse(report["factory_reset_dirty"])
            fr = report["checks"]["factory_reset"]
            self.assertTrue(fr["ok"])
            self.assertFalse(fr["dirty"])
            self.assertEqual(fr["orig_factory_reset_num"], 2)
            self.assertEqual(fr["incremented_to"], 3)
            self.assertEqual(fr["snapshot_reset_count_before"], 2)
            self.assertEqual(fr["snapshot_reset_count_after"], 3)
            self.assertIn("until reinstall", fr["snapshot_reset_count_note"])
            self.assertTrue(fr["factory_reset_num_restored"])
            self.assertTrue(fr["config_restored"])
            self.assertEqual(fr["restore_step_count"], 9)
            # Wrote incremented "3\n", then restored original "2\n"
            self.assertEqual(fr_writes, [(True, "3\n"), (True, "2\n")])
            # First set restored service pandora (1->0) from reconciled snapshot revision with 90s timeout
            self.assertEqual(ctl_calls[1], (f"{SNAP_FR_SHA}|set|pandora|1|0", 90.0))
            # Subsequent sets chained revisions from previous API responses with 90s timeout
            self.assertTrue(ctl_calls[2][0].startswith(f"{SNAP_RESTORED_1}|set|base|0|1"))
            self.assertEqual(ctl_calls[2][1], 90.0)
            self.assertTrue((bundle / "factory-reset-backup.json").is_file())
            self.assertEqual(
                report["artifacts"]["factory_reset_backup"],
                str(bundle / "factory-reset-backup.json"),
            )

    def test_live_check_failure_still_restores_acc_off_and_reports_failed_checks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-check-fail"
            relay_calls: list[bool] = []
            bad_state = _sample_core_state(irq_affinity="irq55=1\nirq38=2\nirq44=2")
            control_ok = (
                "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n"
                '{"ok":true,"transport":"unknown","active":false,"gen":0}\n'
            )

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(
                    smoke,
                    "send_relay_state",
                    side_effect=lambda _p, on, **_kw: relay_calls.append(on),
                ),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    side_effect=self._mock_dps_sequence([0.92, 0.80, 0.55, 0.45, 0.40, 0.35, 0.90]),
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2]),
                mock.patch.object(smoke, "sync_time_once", return_value={"host_utc": "now"}),
                mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                mock.patch.object(smoke, "_fetch_core_state", return_value=bad_state),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(
                    smoke, "_post_control_over_ssh", return_value=(0, control_ok, "")
                ),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(
                        0,
                        _sample_diag_envelope(err=b"stderr noise\n"),
                        _OPENSSH_WARN_STDERR,
                    ),
                ),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(["smoke", "--live", "--skip-install", "--bundle", str(bundle)])

            self.assertEqual(rc, 1)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "failed")
            self.assertEqual(
                set(report["failed_checks"]),
                {"sleep_current", "irq55_affinity", "diag_body"},
            )
            self.assertTrue(report["acc_restored_off"])
            self.assertFalse(report["acc_left_on"])
            self.assertEqual(relay_calls, [False, True, False])

    def test_live_wakes_sleeping_cmu_for_install_when_initially_acc_off(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            zpath = _make_release_zip(td_path / "open-connect-0.3.0-dev.41-usb.zip")
            payload = smoke.inspect_release_zip(zpath)
            bundle = td_path / "smoke-wake"
            relay_calls: list[bool] = []
            core_state = _sample_core_state(
                manifest_no_inst=payload.manifest_bytes.decode("ascii").strip()
            )
            post_install_rec = _sample_record(budget=3, last_boot="-", notice="installed")
            control_ok = (
                'HTTP/1.0 200 OK\r\n\r\n{"ok":true,"transport":"unknown","active":false,"gen":0}\n'
            )

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(
                    smoke,
                    "send_relay_state",
                    side_effect=lambda _p, on, **_kw: relay_calls.append(on),
                ),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                # Initial probe returns None (sleeping), wake returns BOOT1, post-install cold boot returns BOOT2
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[None, BOOT1, BOOT2]),
                mock.patch.object(
                    smoke,
                    "run_ssh_stdin",
                    return_value=(0, f"=== RECORD_AFTER_INSTALL ===\n{post_install_rec}\n", ""),
                ),
                mock.patch.object(smoke, "sync_time_once", return_value={"host_utc": "now"}),
                mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                mock.patch.object(smoke, "_fetch_core_state", return_value=core_state),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(
                    smoke, "_post_control_over_ssh", return_value=(0, control_ok, "")
                ),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(
                        ["smoke", "--live", "--zip", str(zpath), "--bundle", str(bundle)]
                    )

            self.assertEqual(rc, 0)
            # Wake ON -> Cold OFF -> Cold ON -> Cleanup OFF
            self.assertEqual(relay_calls, [True, False, True, False])

    def test_factory_reset_removes_absent_counter_and_restores_even_when_check_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-fr-fail"
            orig_state = _sample_core_state(
                oc_boot_id=OC_BOOT2,
                selected=SNAP_SHA,
                record=_sample_record(cur=SNAP_SHA, last_boot=OC_BOOT2, notice="-"),
                snap_sha=SNAP_SHA,
                reset_count="0",
                config=_sample_oc2_config(
                    base="0",
                    touch="0",
                    warning="1",
                    wireless="0",
                    aa_touch="0",
                    aa_wireless="0",
                    prefer_wireless="0",
                    carplay_enhanced="0",
                    pandora="1",
                ),
            )
            # Simulate bug: warning stayed "1" after factory reset instead of clearing to "0"
            bad_reconciled_state = _sample_core_state(
                oc_boot_id=OC_BOOT3,
                selected=SNAP_FR_SHA,
                record=_sample_record(cur=SNAP_FR_SHA, last_boot=OC_BOOT3, budget=2, notice="-"),
                snap_sha=SNAP_FR_SHA,
                reset_count="1",
                access="0|0|-|755:0:0|644:0:0|12345",
                config=_sample_oc2_config(
                    base="0",
                    touch="0",
                    warning="1",
                    wireless="0",
                    aa_touch="0",
                    aa_wireless="0",
                    prefer_wireless="0",
                    carplay_enhanced="0",
                    pandora="1",
                ),
            )
            fr_writes: list[tuple[bool, str | None]] = []

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state"),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2, BOOT3]),
                mock.patch.object(smoke, "sync_time_once", return_value={"host_utc": "now"}),
                mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                mock.patch.object(
                    smoke,
                    "_fetch_core_state",
                    side_effect=[orig_state, bad_reconciled_state, bad_reconciled_state],
                ),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(
                    smoke,
                    "_post_control_over_ssh",
                    return_value=(
                        0,
                        'HTTP/1.0 200 OK\r\n\r\n{"ok":false,"error":"invalid_request"}\n',
                        "",
                    ),
                ),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(
                    smoke,
                    "_read_factory_reset_num",
                    side_effect=[
                        {"exists": False, "raw": None, "value": 0},
                        {"exists": False, "raw": None, "value": 0},
                    ],
                ),
                mock.patch.object(
                    smoke,
                    "_write_factory_reset_num",
                    side_effect=lambda _h, _c, *, exists, value_text: fr_writes.append(
                        (exists, value_text)
                    ),
                ),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                # Make orig_state reflect aa-wireless=0 so control_aa_transport passes
                orig_state["AA_WIRELESS_ON"] = "0"
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(
                        [
                            "smoke",
                            "--live",
                            "--skip-install",
                            "--bundle",
                            str(bundle),
                            "--factory-reset",
                        ]
                    )

            self.assertEqual(rc, 1)
            report = json.loads(buf.getvalue())
            self.assertFalse(report["factory_reset_dirty"])
            self.assertEqual(report["failed_checks"], ["factory_reset"])
            fr = report["checks"]["factory_reset"]
            self.assertFalse(fr["ok"])
            self.assertFalse(fr["dirty"])
            self.assertIn("warning=1", fr["reason"])
            self.assertTrue(fr["factory_reset_num_restored"])
            # Incremented to "1\n", then removed (exists=False) back to original absent state!
            self.assertEqual(fr_writes, [(True, "1\n"), (False, None)])

    def test_factory_reset_sigterm_during_acc_off_reports_dirty_and_exit_2(self) -> None:
        # B1 / S8 #1 (Part A): SIGTERM during ACC-OFF hold after mutated_fr_num=True
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-fr-sigterm"
            orig_state = _sample_core_state(
                oc_boot_id=OC_BOOT2,
                selected=SNAP_SHA,
                record=_sample_record(cur=SNAP_SHA, last_boot=OC_BOOT2, notice="-"),
                snap_sha=SNAP_SHA,
                reset_count="2",
            )
            sleep_calls = 0

            def _sleep_sigterm(_secs: float) -> None:
                nonlocal sleep_calls
                sleep_calls += 1
                # First cold boot finishes (8 sleep chunks for 40s); trigger SIGTERM on first chunk of FR boot!
                if sleep_calls == 9:
                    os.kill(os.getpid(), signal.SIGTERM)

            write_calls = 0

            def _write_fr(_h, _c, *, exists: bool, value_text: str | None) -> None:
                nonlocal write_calls
                write_calls += 1
                if write_calls == 2:
                    raise smoke.SmokeError("SSH unreachable: CMU ACC is OFF")

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state"),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2]),
                mock.patch.object(smoke, "sync_time_once", return_value={"host_utc": "now"}),
                mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                mock.patch.object(smoke, "_fetch_core_state", return_value=orig_state),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(
                    smoke,
                    "_post_control_over_ssh",
                    return_value=(
                        0,
                        'HTTP/1.0 200 OK\r\n\r\n{"ok":true,"transport":"unknown","active":false,"gen":0}\n',
                        "",
                    ),
                ),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(
                    smoke,
                    "_read_factory_reset_num",
                    return_value={"exists": True, "raw": "2\n", "value": 2},
                ),
                mock.patch.object(smoke, "_write_factory_reset_num", side_effect=_write_fr),
                mock.patch.object(smoke.time, "sleep", side_effect=_sleep_sigterm),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(
                        [
                            "smoke",
                            "--live",
                            "--skip-install",
                            "--bundle",
                            str(bundle),
                            "--factory-reset",
                        ]
                    )

            self.assertEqual(rc, 2)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "unknown")
            self.assertTrue(report["factory_reset_dirty"])
            self.assertEqual(
                report["artifacts"]["factory_reset_backup"],
                str(bundle / "factory-reset-backup.json"),
            )
            self.assertTrue((bundle / "factory-reset-backup.json").is_file())
            fr = report["checks"]["factory_reset"]
            self.assertFalse(fr["ok"])
            self.assertTrue(fr["dirty"])
            self.assertFalse(fr["factory_reset_num_restored"])
            self.assertFalse(fr["config_restored"])
            self.assertEqual(fr["backup_path"], str(bundle / "factory-reset-backup.json"))
            self.assertIn("SIGTERM", fr["reason"])
            self.assertIn("factoryResetNum restore failed", fr["reason"])

    def test_factory_reset_post_boot_exception_probes_and_escalates_if_restore_fails(self) -> None:
        # B1 / S8 #1 (Part B): exception after cold boot (sync_time_once fails) + probe fails -> dirty/exit 2
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-fr-post-exc"
            orig_state = _sample_core_state(
                oc_boot_id=OC_BOOT2,
                selected=SNAP_SHA,
                record=_sample_record(cur=SNAP_SHA, last_boot=OC_BOOT2, notice="-"),
                snap_sha=SNAP_SHA,
                reset_count="2",
            )
            sync_calls = 0

            def _sync_fail_second(_h, _c):
                nonlocal sync_calls
                sync_calls += 1
                if sync_calls == 2:
                    raise RuntimeError("sync_time SSH dropped after cold boot")
                return {"host_utc": "now"}

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state"),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2, BOOT3]),
                mock.patch.object(smoke, "sync_time_once", side_effect=_sync_fail_second),
                mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                mock.patch.object(
                    smoke,
                    "_fetch_core_state",
                    side_effect=[orig_state, smoke.SmokeError("probe ssh timeout")],
                ),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(
                    smoke,
                    "_post_control_over_ssh",
                    return_value=(
                        0,
                        'HTTP/1.0 200 OK\r\n\r\n{"ok":true,"transport":"unknown","active":false,"gen":0}\n',
                        "",
                    ),
                ),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(
                    smoke,
                    "_read_factory_reset_num",
                    side_effect=[
                        {"exists": True, "raw": "2\n", "value": 2},
                        {"exists": True, "raw": "2\n", "value": 2},
                    ],
                ),
                mock.patch.object(smoke, "_write_factory_reset_num"),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(
                        [
                            "smoke",
                            "--live",
                            "--skip-install",
                            "--bundle",
                            str(bundle),
                            "--factory-reset",
                        ]
                    )

            self.assertEqual(rc, 2)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "unknown")
            self.assertTrue(report["factory_reset_dirty"])
            fr = report["checks"]["factory_reset"]
            self.assertTrue(fr["dirty"])
            self.assertTrue(fr["factory_reset_num_restored"])
            self.assertFalse(fr["config_restored"])
            self.assertIn("post-interrupt core state probe failed", fr["reason"])
            self.assertEqual(
                report["artifacts"]["factory_reset_backup"],
                str(bundle / "factory-reset-backup.json"),
            )

    def test_factory_reset_post_boot_exception_recovers_config_when_ssh_reachable(self) -> None:
        # B1: exception after cold boot while SSH is reachable -> probe succeeds & restores config cleanly
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-fr-recover"
            orig_cfg = _sample_oc2_config(
                base="0",
                touch="0",
                warning="1",
                wireless="0",
                aa_touch="0",
                aa_wireless="0",
                prefer_wireless="0",
                carplay_enhanced="0",
                pandora="1",
            )
            orig_state = _sample_core_state(
                oc_boot_id=OC_BOOT2,
                selected=SNAP_SHA,
                aa_wireless_on="0",
                record=_sample_record(cur=SNAP_SHA, last_boot=OC_BOOT2, notice="-"),
                snap_sha=SNAP_SHA,
                reset_count="0",
                config=orig_cfg,
            )
            reconciled_state = _sample_core_state(
                oc_boot_id=OC_BOOT3,
                selected=SNAP_FR_SHA,
                aa_wireless_on="0",
                record=_sample_record(cur=SNAP_FR_SHA, last_boot=OC_BOOT3, budget=2, notice="-"),
                snap_sha=SNAP_FR_SHA,
                reset_count="1",
                config=_factory_clean_oc2_config(),
            )
            restored_state = _sample_core_state(
                oc_boot_id=OC_BOOT3,
                selected=SNAP_FR_SHA,
                aa_wireless_on="0",
                record=_sample_record(
                    cur=SNAP_RESTORED_1, last_boot=OC_BOOT3, budget=3, notice="restart"
                ),
                snap_sha=SNAP_RESTORED_1,
                reset_count="1",
                config=orig_cfg,
            )
            sync_calls = 0

            def _sync_fail_second(_h, _c):
                nonlocal sync_calls
                sync_calls += 1
                if sync_calls == 2:
                    raise RuntimeError("transient clock sync failure")
                return {"host_utc": "now"}

            def _ctl(_h, _c, tail: str, **_kw):
                if tail == "-|aa|transport|-|-":
                    return (
                        0,
                        'HTTP/1.0 200 OK\r\n\r\n{"ok":false,"error":"invalid_request"}\n',
                        "",
                    )
                return (
                    0,
                    f'HTTP/1.0 200 OK\r\n\r\n{{"ok":true,"revision":"{SNAP_RESTORED_1}"}}\n',
                    "",
                )

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state"),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2, BOOT3]),
                mock.patch.object(smoke, "sync_time_once", side_effect=_sync_fail_second),
                mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                mock.patch.object(
                    smoke,
                    "_fetch_core_state",
                    side_effect=[orig_state, reconciled_state, restored_state],
                ),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(smoke, "_post_control_over_ssh", side_effect=_ctl),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(
                    smoke,
                    "_read_factory_reset_num",
                    side_effect=[
                        {"exists": False, "raw": None, "value": 0},
                        {"exists": False, "raw": None, "value": 0},
                    ],
                ),
                mock.patch.object(smoke, "_write_factory_reset_num"),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(
                        [
                            "smoke",
                            "--live",
                            "--skip-install",
                            "--bundle",
                            str(bundle),
                            "--factory-reset",
                        ]
                    )

            # Aborted due to sync error (exit 1), but clean restore succeeded -> NOT dirty!
            self.assertEqual(rc, 1)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "error")
            self.assertFalse(report["factory_reset_dirty"])
            fr = report["checks"]["factory_reset"]
            self.assertFalse(fr["ok"])
            self.assertFalse(fr["dirty"])
            self.assertTrue(fr["factory_reset_num_restored"])
            self.assertTrue(fr["config_restored"])
            self.assertEqual(fr["restore_step_count"], 1)

    def test_factory_reset_refuses_developer_access_before_mutating_flash(self) -> None:
        # B4: refuse --factory-reset if SNAP_ACCESS has uart/ssh/key enabled
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-fr-devacc"
            dev_key = "f" * 64
            orig_state = _sample_core_state(access=f"1|1|{dev_key}|755:0:0|644:0:0|12345")
            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state"),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2]),
                mock.patch.object(smoke, "sync_time_once", return_value={"host_utc": "now"}),
                mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                mock.patch.object(smoke, "_fetch_core_state", return_value=orig_state),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(
                    smoke,
                    "_post_control_over_ssh",
                    return_value=(
                        0,
                        'HTTP/1.0 200 OK\r\n\r\n{"ok":true,"transport":"unknown","active":false,"gen":0}\n',
                        "",
                    ),
                ),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(
                    smoke,
                    "_write_factory_reset_num",
                    side_effect=AssertionError("must not mutate factoryResetNum.txt"),
                ),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(
                        [
                            "smoke",
                            "--live",
                            "--skip-install",
                            "--bundle",
                            str(bundle),
                            "--factory-reset",
                        ]
                    )

            self.assertEqual(rc, 1)
            report = json.loads(buf.getvalue())
            self.assertFalse(report["factory_reset_dirty"])
            self.assertIn("Developer Access", report["error"])
            self.assertFalse(report["checks"]["factory_reset"]["mutated_factory_reset_num"])
            self.assertFalse((bundle / "factory-reset-backup.json").exists())

    def test_factory_reset_set_timeout_waits_for_lock_before_acc_off(self) -> None:
        # B2: POST /control set timeout (rc=124 or rc=28) waits for /tmp/open-connect/lock
        for timeout_rc in (124, 28):
            with self.subTest(timeout_rc=timeout_rc), tempfile.TemporaryDirectory() as td:
                bundle = Path(td) / f"smoke-fr-to-{timeout_rc}"
                orig_cfg = _sample_oc2_config(
                    base="0",
                    touch="0",
                    warning="1",
                    wireless="0",
                    aa_touch="0",
                    aa_wireless="0",
                    prefer_wireless="0",
                    carplay_enhanced="0",
                    pandora="1",
                )
                orig_state = _sample_core_state(
                    oc_boot_id=OC_BOOT2,
                    selected=SNAP_SHA,
                    aa_wireless_on="0",
                    record=_sample_record(cur=SNAP_SHA, last_boot=OC_BOOT2, notice="-"),
                    snap_sha=SNAP_SHA,
                    reset_count="0",
                    config=orig_cfg,
                )
                reconciled_state = _sample_core_state(
                    oc_boot_id=OC_BOOT3,
                    selected=SNAP_FR_SHA,
                    aa_wireless_on="0",
                    record=_sample_record(
                        cur=SNAP_FR_SHA, last_boot=OC_BOOT3, budget=2, notice="-"
                    ),
                    snap_sha=SNAP_FR_SHA,
                    reset_count="1",
                    config=_factory_clean_oc2_config(),
                )
                events: list[str] = []

                def _relay(_p, on: bool, **_kw) -> None:
                    events.append("relay_on" if on else "relay_off")

                def _ctl(_h, _c, tail: str, **_kw):
                    if tail == "-|aa|transport|-|-":
                        return (
                            0,
                            'HTTP/1.0 200 OK\r\n\r\n{"ok":false,"error":"invalid_request"}\n',
                            "",
                        )
                    events.append(f"set_rc_{timeout_rc}")
                    return (timeout_rc, "", "timed out")

                def _lock_wait(_h, _c, *, timeout: float = 15.0) -> bool:
                    events.append(f"lock_wait_{int(timeout)}")
                    return True

                with (
                    mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                    mock.patch.object(smoke, "send_relay_state", side_effect=_relay),
                    mock.patch.object(
                        smoke,
                        "_sample_dps150_once",
                        return_value={"available": False, "error": "not attached"},
                    ),
                    mock.patch.object(
                        smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2, BOOT3]
                    ),
                    mock.patch.object(smoke, "sync_time_once", return_value={"host_utc": "now"}),
                    mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                    mock.patch.object(
                        smoke, "_fetch_core_state", side_effect=[orig_state, reconciled_state]
                    ),
                    mock.patch.object(
                        smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()
                    ),
                    mock.patch.object(
                        smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                    ),
                    mock.patch.object(smoke, "_post_control_over_ssh", side_effect=_ctl),
                    mock.patch.object(smoke, "_wait_for_oc_lock_clear", side_effect=_lock_wait),
                    mock.patch.object(
                        smoke,
                        "run_ssh_bytes",
                        return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                    ),
                    mock.patch.object(
                        smoke,
                        "_read_factory_reset_num",
                        side_effect=[
                            {"exists": False, "raw": None, "value": 0},
                            {"exists": False, "raw": None, "value": 0},
                        ],
                    ),
                    mock.patch.object(smoke, "_write_factory_reset_num"),
                    mock.patch.object(smoke.time, "sleep", return_value=None),
                ):
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = bench.main(
                            [
                                "smoke",
                                "--live",
                                "--skip-install",
                                "--bundle",
                                str(bundle),
                                "--factory-reset",
                            ]
                        )

                self.assertEqual(rc, 2)
                report = json.loads(buf.getvalue())
                self.assertEqual(report["outcome"], "unknown")
                self.assertTrue(report["factory_reset_dirty"])
                # Lock wait MUST happen AFTER set timeout and BEFORE final relay_off!
                self.assertEqual(events[-3:], [f"set_rc_{timeout_rc}", "lock_wait_15", "relay_off"])

    def test_cold_boot_listener_not_ready_and_control_aa_marker_mismatch_fail(self) -> None:
        # B5 + B7 (S8 #4 & #7): listener ready=False fails cold_boot, and aa-wireless=1 with
        # AA_WIRELESS_ON=0 fails control_aa_transport even when API returns gated invalid_request!
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-b5-b7"
            # Active OC2 config has aa-wireless=1, but runtime marker AA_WIRELESS_ON=0
            bad_state = _sample_core_state(aa_wireless_on="0")
            gated_resp = 'HTTP/1.0 200 OK\r\n\r\n{"ok":false,"error":"invalid_request"}\n'

            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state"),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2]),
                mock.patch.object(smoke, "sync_time_once", return_value={"host_utc": "now"}),
                mock.patch.object(
                    smoke,
                    "_wait_for_oc_listener",
                    return_value={
                        "ready": False,
                        "reason": "boot-select did not publish /tmp/open-connect/selected",
                    },
                ),
                mock.patch.object(smoke, "_fetch_core_state", return_value=bad_state),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(
                    smoke, "_post_control_over_ssh", return_value=(0, gated_resp, "")
                ),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(["smoke", "--live", "--skip-install", "--bundle", str(bundle)])

            self.assertEqual(rc, 1)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "failed")
            self.assertIn("cold_boot", report["failed_checks"])
            self.assertFalse(report["checks"]["cold_boot"]["ok"])
            self.assertIn("boot-select", report["checks"]["cold_boot"]["reason"])
            self.assertIn("control_aa_transport", report["failed_checks"])
            self.assertFalse(report["checks"]["control_aa_transport"]["ok"])
            self.assertIn(
                "disagrees with active OC2 config",
                report["checks"]["control_aa_transport"]["reason"],
            )

    def test_factory_reset_fails_when_service_pandora_not_reset_or_listener_or_sleep_fails(
        self,
    ) -> None:
        # B7 / S8 #7 + S2: _run_factory_reset_stage catches service.pandora=0, listener ready=False,
        # sleep current fail, and nvram mismatch on restore!
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-fr-svc"
            bundle.mkdir()
            orig_cfg_text = _sample_oc2_config(
                base="0",
                touch="0",
                warning="0",
                wireless="0",
                aa_touch="0",
                aa_wireless="0",
                prefer_wireless="0",
                carplay_enhanced="0",
                pandora="0",
            )
            orig_state = _sample_core_state(
                oc_boot_id=OC_BOOT2,
                selected=SNAP_SHA,
                aa_wireless_on="0",
                record=_sample_record(cur=SNAP_SHA, last_boot=OC_BOOT2, notice="-"),
                snap_sha=SNAP_SHA,
                reset_count="0",
                config=orig_cfg_text,
            )
            # Bug: service.pandora stayed "0" instead of resetting to stock default "1"
            bad_rec_state = _sample_core_state(
                oc_boot_id=OC_BOOT3,
                selected=SNAP_FR_SHA,
                aa_wireless_on="0",
                record=_sample_record(cur=SNAP_FR_SHA, last_boot=OC_BOOT3, budget=2, notice="-"),
                snap_sha=SNAP_FR_SHA,
                reset_count="1",
                config=orig_cfg_text,
            )
            # Also verify S2: nvram mismatch after restore fails config restore
            bad_nvram_state = _sample_core_state(
                oc_boot_id=OC_BOOT3,
                selected=SNAP_FR_SHA,
                aa_wireless_on="0",
                record=_sample_record(cur=SNAP_FR_SHA, last_boot=OC_BOOT3, budget=2, notice="-"),
                snap_sha=SNAP_FR_SHA,
                reset_count="1",
                config=orig_cfg_text.replace("nvram=disable", "nvram=enable"),
            )

            with (
                mock.patch.object(
                    smoke,
                    "_read_factory_reset_num",
                    side_effect=[
                        {"exists": False, "raw": None, "value": 0},
                        {"exists": False, "raw": None, "value": 0},
                    ],
                ),
                mock.patch.object(smoke, "_write_factory_reset_num"),
                mock.patch.object(
                    smoke,
                    "_perform_cold_acc_boot",
                    return_value={
                        "prev_boot_id": BOOT2,
                        "boot_id": BOOT3,
                        "ssh_wait_s": 34.0,
                        "clock_sync": {"host_utc": "now"},
                        "listener": {"ready": False, "reason": "listener timeout"},
                        "sleep_current_check": {
                            "ok": False,
                            "status": "fail",
                            "reason": "sleep current 0.450 A >= 0.15 A",
                        },
                        "dps_samples": [],
                    },
                ),
                mock.patch.object(
                    smoke, "_fetch_core_state", side_effect=[bad_rec_state, bad_nvram_state]
                ),
            ):
                res = smoke._run_factory_reset_stage(
                    host="cmu-bench",
                    ssh_config=None,
                    acc_port="/dev/cu.relay",
                    off_seconds=40.0,
                    boot_timeout=120.0,
                    dps_port=None,
                    owner="test",
                    bundle_dir=bundle,
                    orig_boot_id=BOOT2,
                    orig_record=smoke.parse_oc_record(orig_state["RECORD"]),
                    orig_config=smoke.parse_oc2_config(orig_cfg_text),
                    orig_state=orig_state,
                    set_acc_state=lambda _s: None,
                )

            self.assertFalse(res["ok"])
            self.assertIn("service.pandora=0", res["reason"])
            self.assertIn("listener timeout", res["reason"])
            self.assertIn("sleep current 0.450 A", res["reason"])
            self.assertIn("nvram:enable!=disable", res["reason"])

    def test_dps150_output_off_preflight_refusal(self) -> None:
        # S8 #8: DPS-150 output OFF refuses before touching ACC or SSH
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-dps-off"
            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state") as m_relay,
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={
                        "available": True,
                        "timestamp": "2026-12-04T00:00:00Z",
                        "port": "/dev/cu.dps",
                        "output_on": False,
                        "vout_v": 0.0,
                        "iout_a": 0.0,
                        "pout_w": 0.0,
                    },
                ),
                mock.patch.object(
                    smoke, "_probe_cmu_boot_id", side_effect=AssertionError("should not probe SSH")
                ),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(["smoke", "--live", "--skip-install", "--bundle", str(bundle)])

            self.assertEqual(rc, 1)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "error")
            self.assertIn("12 V B+ output is OFF", report["error"])
            # ACC was never turned ON; finally turns ACC OFF once for safety
            m_relay.assert_called_once_with("/dev/cu.relay", False)

    def test_wcp_skips_when_sole_station_is_active_wireless_aa(self) -> None:
        # S5 end-to-end: aa|transport active=true, transport=wireless + 1 wlan0 station -> WCP skipped
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "smoke-wcp-aa-skip"
            control_aa_active = (
                "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n"
                '{"ok":true,"transport":"wireless","active":true,"gen":4}\n'
            )
            with (
                mock.patch.object(smoke, "discover_relay_port", return_value="/dev/cu.relay"),
                mock.patch.object(smoke, "send_relay_state"),
                mock.patch.object(
                    smoke,
                    "_sample_dps150_once",
                    return_value={"available": False, "error": "not attached"},
                ),
                mock.patch.object(smoke, "_probe_cmu_boot_id", side_effect=[BOOT1, BOOT2]),
                mock.patch.object(smoke, "sync_time_once", return_value={"host_utc": "now"}),
                mock.patch.object(smoke, "_wait_for_oc_listener", return_value={"ready": True}),
                mock.patch.object(smoke, "_fetch_core_state", return_value=_sample_core_state()),
                mock.patch.object(smoke, "_fetch_mapped_sos_raw", return_value=_sample_maps_raw()),
                mock.patch.object(
                    smoke, "_fetch_ignition_raw", return_value=_sample_ignition_raw()
                ),
                mock.patch.object(
                    smoke, "_post_control_over_ssh", return_value=(0, control_aa_active, "")
                ),
                mock.patch.object(
                    smoke,
                    "run_ssh_bytes",
                    return_value=(0, _sample_diag_envelope(), _OPENSSH_WARN_STDERR),
                ),
                mock.patch.object(smoke, "_fetch_wcp_wakeup_raw", return_value=_sample_wcp_raw()),
                mock.patch.object(smoke.time, "sleep", return_value=None),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(
                        [
                            "smoke",
                            "--live",
                            "--skip-install",
                            "--bundle",
                            str(bundle),
                            "--check-wcp",
                        ]
                    )

            self.assertEqual(rc, 0)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["outcome"], "passed")
            self.assertIn("wcp_wakeup_rate", report["skipped_checks"])
            self.assertEqual(report["checks"]["wcp_wakeup_rate"]["status"], "skipped")
            self.assertIn("Wireless Android Auto", report["checks"]["wcp_wakeup_rate"]["reason"])

    def test_aa_density_oc2_parsing_so_requirements_and_restore_plan(self) -> None:
        # Valid aa-density modes 0, 1, 2
        for mode in ("0", "1", "2"):
            raw = "OC2\naa-density=" + mode + "\n" + _sample_oc2_config().split("\n", 1)[1]
            cfg = smoke.parse_oc2_config(raw)
            self.assertEqual(cfg["aa-density"], mode)

        # Reject invalid aa-density values and reserved service-id collision
        for bad_val in ("3", "120", "01", "-1"):
            bad = "OC2\naa-density=" + bad_val + "\n" + _sample_oc2_config().split("\n", 1)[1]
            with self.assertRaises(smoke.SmokeError):
                smoke.parse_oc2_config(bad)

        bad_svc = _sample_oc2_config().replace(
            "service-ids=android-auto,pandora\n",
            "service-ids=aa-density,android-auto,pandora\nservice.aa-density=1\n",
        )
        with self.assertRaises(smoke.SmokeError):
            smoke.parse_oc2_config(bad_svc)

        # expected_so_requirements: aa-density alone requires aa.so iff service.android-auto=1
        base_clean = _factory_clean_oc2_config().split("\n", 1)[1]
        for mode in ("1", "2"):
            cfg_on = smoke.parse_oc2_config(f"OC2\naa-density={mode}\n{base_clean}")
            self.assertTrue(smoke.expected_so_requirements(cfg_on)["aa"])

            cfg_aa_off = smoke.parse_oc2_config(
                f"OC2\naa-density={mode}\n{base_clean}".replace(
                    "service.android-auto=1", "service.android-auto=0"
                )
            )
            self.assertFalse(smoke.expected_so_requirements(cfg_aa_off)["aa"])

        cfg_zero = smoke.parse_oc2_config(f"OC2\naa-density=0\n{base_clean}")
        self.assertFalse(smoke.expected_so_requirements(cfg_zero)["aa"])

        # factory_reset_restore_plan restores non-zero aa-density
        orig = smoke.parse_oc2_config(f"OC2\naa-density=2\n{base_clean}")
        reconciled = smoke.parse_oc2_config(f"OC2\naa-density=0\n{base_clean}")
        plan = smoke.factory_reset_restore_plan(orig, reconciled)
        self.assertIn(("aa-density", "0", "2"), plan)


if __name__ == "__main__":
    unittest.main()
