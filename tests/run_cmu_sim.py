#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Real-CMU end-to-end integration test suite powered by open-connect-sim.

Runs an unmodified ``make release`` USB installer bundle against stock Mazda Connect
firmware (real ARMv7 Opera 12, real ``jciMMUI``, real ``wayland-viv-compositor``,
real ``sm``, real BusyBox ``tcpsvd``, and unmodified freestanding ARMv7 Open Connect
ELFs) inside the native ``open-connect-sim`` simulator:

  Phase 1: Stock boot & cold USB install (exact 19 OEM SHA-256 pins + Opera dialog).
  Phase 2: Post-install boot, NVRAM & listener verification, Settings UI toggle
           (Opera -> BusyBox tcpsvd -> ARMv7 ``api`` saving ``base=1``), and real
           Settings UI ``Apply changes`` -> ``Restart`` reboot trigger.
  Phase 3: ``Startup optimizations`` activation (exact ``ffx01`` ``read_ahead_kb == "4"``
           without ``base_read_ahead_unavailable``, ``vui-hold.so`` / ``v.xml`` /
           inlined ``logDefaults.__global__ = "warn";`` / ``COMMON_LOG_LEVEL=Warn``),
           real ARMv7 ``ignition`` QuickStart resume clearing, full 3-strike boot-budget
           fallback to stock (``budget 2 -> 1 -> 0 -> stock`` + NVRAM rollback), and
           ACC-off recovery back to active Open Connect.
  Phase 4: Trigger-gated USB diagnostic log capture (``open-connect-log`` ->
           sanitized ``open-connect-diagnostics.txt``), installed USB re-plug via
           ``OC_USB_OFFER_V1`` (without legacy ``Opera.Navigate``), ``Cancel`` dismissal,
           and clean ``Uninstall`` restoring exact stock ``/usr/bin/autostart``,
           ``/usr/bin/runlogin``, and ``/etc/ssh/sshd_config``.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import time
import zlib
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
OFFER_RE = re.compile(r"^(session-[a-zA-Z0-9]{6})\|([a-f0-9]{32})$")
STOCK_FILES = (
    "/usr/bin/autostart",
    "/usr/bin/runlogin",
    "/etc/ssh/sshd_config",
)


def _resolve_usb_bundle(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit).expanduser().resolve()
        if not path.is_dir():
            raise FileNotFoundError(f"USB bundle directory does not exist: {path}")
        return path
    candidates = sorted(glob.glob(str(ROOT / "runs/release/usb/open-connect-*-usb")))
    if not candidates:
        raise FileNotFoundError(
            "No built USB bundle found under runs/release/usb/open-connect-*-usb; "
            "run `make release OUT=runs/release` or pass --usb-bundle."
        )
    return Path(candidates[-1]).resolve()


def _count_log(cmu, substr: str) -> int:
    return sum(1 for line in cmu.logs() if substr in line)


def _wait_new_log(cmu, substr: str, prev_count: int, *, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _count_log(cmu, substr) > prev_count:
            return
        time.sleep(0.1)
    raise TimeoutError(f"Timed out after {timeout:.1f}s waiting for new log matching {substr!r}")


def _png_body_hash(png_bytes: bytes, *, skip_rows: int = 80) -> str:
    """Hash raw PNG scanline bytes below ``skip_rows`` (ignores status bar clock & SBN toasts)."""
    if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Invalid PNG header")
    pos = 8
    width = height = 0
    color_type = 2
    idat = bytearray()
    while pos + 8 <= len(png_bytes):
        length, ctype = struct.unpack(">I4s", png_bytes[pos : pos + 8])
        data = png_bytes[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, _bit_depth, color_type = struct.unpack(">IIBB", data[:10])
        elif ctype == b"IDAT":
            idat.extend(data)
        elif ctype == b"IEND":
            break
    channels = 4 if color_type == 6 else 3
    stride = 1 + width * channels
    raw = zlib.decompress(bytes(idat))
    offset = min(skip_rows, height) * stride
    return hashlib.blake2b(raw[offset:], digest_size=8).hexdigest()


def _body_hash(cmu, frame_path: Path) -> str:
    """Hash framebuffer pixels below the 80px status bar (ignores clock ticks & SBN toasts)."""
    cmu.screenshot(frame_path)
    return _png_body_hash(frame_path.read_bytes())


def _wait_for_body_change(cmu, prev_hash: str, frame_path: Path, *, timeout: float = 25.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cur = _body_hash(cmu, frame_path)
        if cur != prev_hash:
            return cur
        time.sleep(0.2)
    raise TimeoutError(f"Screen body did not change from {prev_hash} within {timeout:.1f}s")


def _read_record_fields(cmu) -> list[str]:
    res = cmu.exec("cat /tmp/mnt/data_persist/open-connect/record")
    if res.returncode != 0:
        raise AssertionError(f"Failed to read Open Connect record: {res.output!r}")
    fields = res.output.strip().split("|")
    if len(fields) != 13:
        raise AssertionError(f"Expected 13 record fields, got {len(fields)}: {res.output!r}")
    return fields


def _hash_guest_files(cmu, paths: tuple[str, ...]) -> dict[str, str]:
    digests: dict[str, str] = {}
    for p in paths:
        res = cmu.exec(f"if [ -f {p} ]; then openssl dgst -sha256 < {p}; else echo ABSENT; fi")
        assert res.returncode == 0, f"Failed to inspect {p}: {res.output!r}"
        digests[p] = res.output.strip()
    return digests


def _wait_listener(cmu, *, timeout: float = 25.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = cmu.exec("test -f /tmp/open-connect/listener && cat /tmp/open-connect/listener")
        if res.returncode == 0 and res.output.strip():
            return res.output.strip()
        time.sleep(0.5)
    raise AssertionError("Settings listener /tmp/open-connect/listener did not start")


def _dump_open_connect_diag(cmu) -> None:
    """Print scrubbed Open Connect-only runtime state on failure (zero OEM logs)."""
    cmd = (
        "for f in "
        "/tmp/mnt/data_persist/open-connect/record "
        "/tmp/open-connect/selected "
        "/tmp/open-connect/listener "
        "/tmp/open-connect/usb-listener "
        "/tmp/open-connect/startup-times "
        "/tmp/open-connect/usb-runtime/offer; do "
        'echo "=== $f ==="; '
        'if [ -f "$f" ]; then cat "$f"; else echo ABSENT; fi; '
        "done"
    )
    try:
        res = cmu.exec(cmd, timeout=10.0)
        scrubbed = re.sub(r"\b[a-f0-9]{32}\b", "<token>", res.output)
        print(f"[diag] Open Connect state on failure:\n{scrubbed}", file=sys.stderr, flush=True)
    except Exception as exc:
        print(f"[diag] Unable to collect Open Connect state: {exc}", file=sys.stderr, flush=True)


def _maybe_shot(cmu, save_screenshots: bool, path: Path) -> None:
    if save_screenshots:
        cmu.screenshot(path)


def _assert_offer_and_no_legacy_nav(cmu, nav_before: int) -> tuple[str, str]:
    r_offer = cmu.exec("cat /tmp/open-connect/usb-runtime/offer")
    assert r_offer.returncode == 0, f"Failed to read OC_USB_OFFER_V1 offer: {r_offer.output!r}"
    offer_match = OFFER_RE.match(r_offer.output.strip())
    assert offer_match is not None, "Malformed OC_USB_OFFER_V1 offer format"
    offer_session, offer_token = offer_match.groups()

    r_rt = cmu.exec(
        'basename "$(readlink -f /tmp/open-connect/usb-runtime)" && '
        "cat /tmp/open-connect/usb-runtime/token"
    )
    rt_lines = r_rt.output.splitlines()
    assert r_rt.returncode == 0 and len(rt_lines) == 2 and rt_lines[0] == offer_session, (
        f"Offer session mismatch against usb-runtime: {rt_lines[:1]!r} vs {offer_session!r}"
    )
    assert rt_lines[1] == offer_token, "Offer token mismatch against usb-runtime/token"
    assert _count_log(cmu, "__ocUSBLoading") == nav_before, (
        "Unexpected legacy Opera.Navigate __ocUSBLoading fallback on OC_USB_OFFER_V1 re-plug"
    )
    return offer_session, offer_token


def run_suite(
    *,
    sim_dir: Path,
    state_dir: Path,
    usb_bundle: Path,
    artifacts_dir: Path,
    run_name: str,
    boot_timeout: float,
    save_screenshots: bool,
) -> dict[str, object]:
    if str(sim_dir) not in sys.path:
        sys.path.insert(0, str(sim_dir))

    from cmu_sim.harness import SimHarness

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    t_start = time.monotonic()
    summary: dict[str, object] = {
        "usb_bundle": usb_bundle.name,
        "phases": {},
    }

    with (
        tempfile.TemporaryDirectory(prefix="oc-sim-poll-") as poll_td,
        SimHarness.native(
            state_dir=str(state_dir),
            run_name=run_name,
            headless=True,
            auto_agree=True,
            writable_rootfs=True,
            ready_timeout=boot_timeout,
            failure_artifact_dir=(artifacts_dir / "failures") if save_screenshots else None,
        ) as cmu,
    ):
        poll_frame = Path(poll_td) / "frame.png"
        try:
            # Phase 1: Stock boot + Cold USB Install
            assert cmu.disclaimer_seen, "Expected stock Disclaimer screen on initial boot"
            stock_hashes = _hash_guest_files(cmu, STOCK_FILES)
            assert all(v != "ABSENT" for v in stock_hashes.values()), (
                f"Missing stock baseline file(s): {stock_hashes!r}"
            )
            print(
                f"[phase 1] Stock boot OK (autostart={stock_hashes['/usr/bin/autostart']})",
                flush=True,
            )

            cmu.insert_usb(usb_bundle, slot="sda1")
            h0 = _body_hash(cmu, poll_frame)
            r_usb = cmu.trigger_usb_autoupdate("sda1")
            assert r_usb.returncode == 0, f"USB autoupdate failed: {r_usb.output}"
            _wait_for_body_change(cmu, h0, poll_frame, timeout=25.0)
            cmu.wait_for_screen_settle(quiet_sec=0.8, timeout=10.0)
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "01-install-dialog.png")

            # Select "Install" (button2: cw + select)
            cmu.key("cw")
            time.sleep(0.4)
            cmu.key("select")
            assert cmu.wait_for_reboot_request(timeout=90.0), "USB installer did not request reboot"
            summary["phases"]["cold_usb_install"] = "ok"
            print("[phase 1] Cold USB install completed & requested reboot", flush=True)

            # Phase 2: Post-install boot + Settings toggle + real "Apply changes" UI reboot
            cmu.eject_usb("sda1")
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)

            r_nv = cmu.exec("cat /sys/class/nvram/nv-config/keys/lvds_speed_restriction")
            assert r_nv.returncode == 0 and r_nv.output.strip() == "disable", (
                f"Expected NVRAM lvds_speed_restriction=disable, got: {r_nv.output!r}"
            )
            rec1 = _read_record_fields(cmu)
            assert rec1[1] == "active" and rec1[9] == "2", f"Unexpected post-install record: {rec1}"
            listener_info = _wait_listener(cmu, timeout=25.0)
            print(
                f"[phase 2] Installed boot OK (NVRAM=disable, budget={rec1[9]}, "
                f"listener={listener_info})",
                flush=True,
            )

            # Wait for "Open Connect installed" completion dialog and open Settings
            time.sleep(3.5)
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "02-installed-complete.png")

            n_list = _count_log(cmu, "template transition complete for List2Tmplt")
            cmu.key("cw")
            time.sleep(0.4)
            cmu.key("select")
            _wait_new_log(cmu, "template transition complete for List2Tmplt", n_list, timeout=20.0)
            cmu.wait_for_screen_settle(quiet_sec=1.0, timeout=10.0)
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "03-settings-open.png")

            # Toggle "Startup optimizations" (row 2: cw, cw, select) and confirm "Enable"
            h_pre = _body_hash(cmu, poll_frame)
            cmu.key("cw")
            time.sleep(0.3)
            cmu.key("cw")
            time.sleep(0.3)
            cmu.key("select")
            _wait_for_body_change(cmu, h_pre, poll_frame, timeout=10.0)
            cmu.wait_for_screen_settle(quiet_sec=0.5, timeout=5.0)
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "04-enable-startup-opt.png")
            cmu.key("cw")
            time.sleep(0.3)
            cmu.key("select")

            deadline = time.monotonic() + 20.0
            rec_after: list[str] = []
            active_cfg = ""
            while time.monotonic() < deadline:
                rec_cur = _read_record_fields(cmu)
                snap_id = rec_cur[5]
                if snap_id != rec1[5] and rec_cur[12] == "restart":
                    r_cfg = cmu.exec(
                        f"cat /tmp/mnt/data_persist/open-connect/snapshots/{snap_id}/config"
                    )
                    if r_cfg.returncode == 0 and "base=1" in r_cfg.output.splitlines():
                        rec_after = rec_cur
                        active_cfg = r_cfg.output
                        break
                time.sleep(0.5)
            assert rec_after and "base=1" in active_cfg.splitlines(), (
                f"Expected active snapshot config base=1 with restart notice, "
                f"got rec={_read_record_fields(cmu)!r}"
            )
            assert rec_after[9] == "3", (
                f"Expected Settings save to refresh budget=3, got {rec_after}"
            )
            cmu.wait_for_screen_settle(quiet_sec=0.8, timeout=5.0)
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "05-settings-toggled.png")

            # Scroll from row 2 ("Startup optimizations") down 6 rows to row 8 ("Apply changes"):
            # CarPlay & AA -> Audio sources -> Commander Dial -> Backup & restore ->
            # Developer options -> Apply changes
            for _ in range(6):
                cmu.key("cw")
                time.sleep(0.25)
            h_apply = _body_hash(cmu, poll_frame)
            cmu.key("select")
            _wait_for_body_change(cmu, h_apply, poll_frame, timeout=10.0)
            cmu.wait_for_screen_settle(quiet_sec=0.5, timeout=5.0)
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "05b-apply-changes-dialog.png")
            # Confirm "Restart" (button2: cw + select)
            cmu.key("cw")
            time.sleep(0.3)
            cmu.key("select")
            assert cmu.wait_for_reboot_request(timeout=30.0), (
                "Settings 'Apply changes' -> 'Restart' did not request reboot"
            )
            summary["phases"]["settings_ui_and_apply_changes"] = "ok"
            print(
                "[phase 2] Verified live Settings UI -> tcpsvd -> ARMv7 api saved base=1 "
                "& 'Apply changes' triggered reboot",
                flush=True,
            )

            # Phase 3a: Reboot into base=1 (budget 3 -> 2) + QuickStart ACC-off/resume
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
            rec2 = _read_record_fields(cmu)
            assert rec2[1] == "active" and rec2[9] == "2", f"Unexpected base=1 boot record: {rec2}"
            assert rec2[11] != rec1[11], f"Expected distinct boot_id after reboot: {rec2[11]}"
            assert rec2[10] == "-", f"Expected clean initial rec[10]='-', got {rec2[10]!r}"

            r_ra = cmu.exec("cat /sys/devices/virtual/block/ffx01/queue/read_ahead_kb")
            assert r_ra.returncode == 0 and r_ra.output.splitlines() == ["4"], (
                f"Expected exact single-line read_ahead_kb='4', got: {r_ra.output!r}"
            )
            r_times = cmu.exec("cat /tmp/open-connect/startup-times")
            assert (
                r_times.returncode == 0 and "base_read_ahead_unavailable" not in r_times.output
            ), f"boot-select reported base_read_ahead_unavailable: {r_times.output!r}"
            r_stage = cmu.exec(
                "test -e /tmp/open-connect/vui-hold.so && "
                "test -e /tmp/open-connect/v.xml && "
                "test -L /tmp/open-connect/vui-plugins && "
                "grep -Fq 'logDefaults.__global__ = \"warn\";' /tmp/open-connect/feature/index.html && "
                "cat /tmp/common/log/settings.txt"
            )
            assert r_stage.returncode == 0 and r_stage.output.strip() == "COMMON_LOG_LEVEL=Warn", (
                f"Expected base=1 staging + COMMON_LOG_LEVEL=Warn, got: {r_stage.output!r}"
            )

            # Hold ACC=0 >= 3s -> verify real ARMv7 ignition records rec[10] == boot_id
            boot_id_2 = rec2[11]
            cmu.set_acc(0)
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                if _read_record_fields(cmu)[10] == boot_id_2:
                    break
                time.sleep(0.5)
            else:
                raise AssertionError(
                    f"ignition did not persist ACC-off ack for {boot_id_2}; "
                    f"got {_read_record_fields(cmu)}"
                )

            # Restore ACC=1 in same kernel -> verify QuickStart resume clears rec[10] to '-'
            cmu.set_acc(1)
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if _read_record_fields(cmu)[10] == "-":
                    break
                time.sleep(0.5)
            else:
                raise AssertionError(
                    f"ignition did not clear ACC-off ack on QuickStart resume; "
                    f"got {_read_record_fields(cmu)}"
                )
            summary["phases"]["base_opt_and_ignition"] = "ok"
            print(
                "[phase 3a] Verified base=1 (exact read_ahead_kb=4, Warn log, vui-hold.so) "
                "& ignition ACC-off/QuickStart resume",
                flush=True,
            )

            # Phase 3b: 3-strike boot-budget fallback (2 -> 1 -> 0 -> stock) + ACC-off recovery
            for expected_budget in ("1", "0"):
                cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
                rec_strike = _read_record_fields(cmu)
                assert rec_strike[1] == "active" and rec_strike[9] == expected_budget, (
                    f"Expected budget={expected_budget} after unclean reboot, got {rec_strike}"
                )
                r_sel = cmu.exec("test -f /tmp/open-connect/selected")
                assert r_sel.returncode == 0, (
                    f"Expected Open Connect active at budget={expected_budget}"
                )

            # 4th consecutive unclean boot (budget == 0) must fall back cleanly to stock!
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=True)
            assert cmu.disclaimer_seen, "Expected stock Disclaimer screen on 3-strike fallback boot"
            r_fb = cmu.exec(
                "test ! -e /tmp/open-connect/selected && "
                "test ! -e /sys/class/nvram/nv-config/keys/lvds_speed_restriction"
            )
            assert r_fb.returncode == 0, (
                f"Expected selected & NVRAM rollback on 3-strike fallback: {r_fb.output!r}"
            )
            rec_fb = _read_record_fields(cmu)
            assert rec_fb[1] == "active" and rec_fb[9] == "0", (
                f"Unexpected fallback record: {rec_fb}"
            )

            # Even on stock fallback, ignition must still observe ACC=0 >= 3s to renew budget!
            fb_boot_id = rec_fb[11]
            cmu.set_acc(0)
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                if _read_record_fields(cmu)[10] == fb_boot_id:
                    break
                time.sleep(0.5)
            else:
                raise AssertionError(
                    f"ignition did not record ACC-off on fallback boot {fb_boot_id}; "
                    f"got {_read_record_fields(cmu)}"
                )

            # Next boot after clean ACC-off must automatically recover Open Connect + NVRAM!
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
            rec_rec = _read_record_fields(cmu)
            assert rec_rec[1] == "active" and rec_rec[9] == "2", (
                f"Expected ACC-off recovery to restore budget=2, got {rec_rec}"
            )
            r_rec = cmu.exec(
                "test -f /tmp/open-connect/selected && "
                "cat /sys/class/nvram/nv-config/keys/lvds_speed_restriction && "
                "cat /sys/devices/virtual/block/ffx01/queue/read_ahead_kb"
            )
            assert r_rec.returncode == 0 and r_rec.output.splitlines() == ["disable", "4"], (
                f"Expected recovered Open Connect + NVRAM=disable + read_ahead_kb=4, "
                f"got: {r_rec.output!r}"
            )
            summary["phases"]["three_strike_fallback_and_recovery"] = "ok"
            print(
                "[phase 3b] Verified 3-strike stock fallback (NVRAM rollback + Disclaimer) "
                "& automatic ACC-off recovery back to active Open Connect",
                flush=True,
            )

            # Phase 4: USB diag capture (#290) + OC_USB_OFFER_V1 Cancel + Uninstall
            _wait_listener(cmu, timeout=25.0)
            usb_diag_dir = Path(poll_td) / "usb-with-diag"
            shutil.copytree(usb_bundle, usb_diag_dir)
            (usb_diag_dir / "open-connect-log").write_text("")

            nav_before = _count_log(cmu, "__ocUSBLoading")
            cmu.insert_usb(usb_diag_dir, slot="sda1")
            h3 = _body_hash(cmu, poll_frame)
            r_usb2 = cmu.trigger_usb_autoupdate("sda1")
            assert r_usb2.returncode == 0, f"Installed USB re-plug failed: {r_usb2.output}"
            _wait_for_body_change(cmu, h3, poll_frame, timeout=30.0)
            cmu.wait_for_screen_settle(quiet_sec=1.0, timeout=10.0)
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "06-usb-replug-dialog.png")

            _offer_sess, offer_token = _assert_offer_and_no_legacy_nav(cmu, nav_before)

            # Verify #290 trigger-gated USB diagnostic log capture & token sanitization
            r_diag = cmu.exec("cat /tmp/mnt/sda1/open-connect-diagnostics.txt")
            assert r_diag.returncode == 0, (
                f"Expected open-connect-diagnostics.txt on USB with open-connect-log trigger: "
                f"{r_diag.output!r}"
            )
            assert "=== SYSTEM ===" in r_diag.output and "=== NETWORK ===" in r_diag.output, (
                "Missing expected diagnostic sections in open-connect-diagnostics.txt"
            )
            assert offer_token not in r_diag.output, (
                "USB diagnostic log leaked OC_USB_OFFER_V1 session token!"
            )

            # Click "Cancel" (button1: select) and verify clean dismissal + USB session teardown
            h_cancel = _body_hash(cmu, poll_frame)
            cmu.key("select")
            _wait_for_body_change(cmu, h_cancel, poll_frame, timeout=15.0)
            cmu.wait_for_screen_settle(quiet_sec=0.8, timeout=10.0)
            assert not cmu.reboot_requested(), "Cancel unexpectedly triggered reboot"
            _wait_listener(cmu, timeout=10.0)

            # Wait for cancelled session.sh to stop usb-service.sh and release open-connect-usb.lock
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                r_idle = cmu.exec(
                    "test ! -e /tmp/open-connect/usb-runtime && "
                    "test ! -e /tmp/open-connect/usb-listener && "
                    "/bin/busybox flock -n /tmp/open-connect-usb.lock true"
                )
                if r_idle.returncode == 0:
                    break
                time.sleep(0.3)
            else:
                raise AssertionError(
                    "Cancelled USB maintenance session did not release usb-runtime/lock in time"
                )

            # Re-insert USB and select "Uninstall" (button3: cw, cw, select)
            cmu.eject_usb("sda1")
            time.sleep(0.5)
            nav_before2 = _count_log(cmu, "__ocUSBLoading")
            cmu.insert_usb(usb_bundle, slot="sda1")
            h4 = _body_hash(cmu, poll_frame)
            r_usb3 = cmu.trigger_usb_autoupdate("sda1")
            assert r_usb3.returncode == 0, f"Second USB re-plug failed: {r_usb3.output}"
            _wait_for_body_change(cmu, h4, poll_frame, timeout=30.0)
            cmu.wait_for_screen_settle(quiet_sec=1.0, timeout=10.0)
            _assert_offer_and_no_legacy_nav(cmu, nav_before2)

            cmu.key("cw")
            time.sleep(0.3)
            cmu.key("cw")
            time.sleep(0.3)
            cmu.key("select")
            assert cmu.wait_for_reboot_request(timeout=90.0), "Uninstall did not request reboot"

            cmu.eject_usb("sda1")
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=True)
            assert cmu.disclaimer_seen, "Expected stock Disclaimer screen to return after uninstall"

            r_chk = cmu.exec(
                "test ! -e /usr/bin/open-connect-boot-select && "
                "test ! -e /sys/class/nvram/nv-config/keys/lvds_speed_restriction && "
                "test ! -e /tmp/mnt/data_persist/open-connect && "
                "test ! -e /tmp/open-connect"
            )
            assert r_chk.returncode == 0, f"Post-uninstall leftover state found: {r_chk.output!r}"

            post_hashes = _hash_guest_files(cmu, STOCK_FILES)
            assert post_hashes == stock_hashes, (
                f"Post-uninstall stock file SHA mismatch: {post_hashes!r} vs {stock_hashes!r}"
            )
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "07-post-uninstall-home.png")
            summary["phases"]["usb_diag_cancel_and_uninstall"] = "ok"
            print(
                "[phase 4] Verified USB diagnostics (#290), OC_USB_OFFER_V1 Cancel, "
                "& clean Uninstall back to exact stock",
                flush=True,
            )
        except Exception:
            _dump_open_connect_diag(cmu)
            raise

    summary["elapsed_sec"] = round(time.monotonic() - t_start, 2)
    (artifacts_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"=== ALL CMU SIMULATOR E2E PHASES PASSED in {summary['elapsed_sec']}s ===", flush=True)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Open Connect real-CMU simulator E2E suite.")
    parser.add_argument(
        "--sim-dir",
        default=os.environ.get("OC_SIM_DIR", str(ROOT.parent / "open-connect-sim")),
        help="Path to open-connect-sim checkout (default: $OC_SIM_DIR or ../open-connect-sim).",
    )
    parser.add_argument(
        "--state-dir",
        default=os.environ.get(
            "OC_SIM_STATE_DIR", str(Path.home() / ".cache" / "open-connect-sim")
        ),
        help="Path to open-connect-sim cache/state dir (default: $OC_SIM_STATE_DIR).",
    )
    parser.add_argument(
        "--usb-bundle",
        default=os.environ.get("OC_USB_BUNDLE"),
        help="Path to built open-connect-*-usb directory (default: runs/release/usb/*).",
    )
    parser.add_argument(
        "--artifacts-dir",
        default=os.environ.get("OC_SIM_ARTIFACTS", str(ROOT / "runs" / "cmu-sim-e2e")),
        help="Directory to write summary.json (and optional screenshots).",
    )
    parser.add_argument(
        "--run-name",
        default="open-connect-e2e",
        help="Simulator run directory name inside state-dir/runs/.",
    )
    parser.add_argument(
        "--boot-timeout",
        type=float,
        default=120.0,
        help="Per-boot readiness timeout in seconds (default: 120).",
    )
    parser.add_argument(
        "--save-screenshots",
        action="store_true",
        help="Save local PNG screenshots and failure logs (disabled by default for public CI).",
    )
    args = parser.parse_args()

    run_suite(
        sim_dir=Path(args.sim_dir).expanduser().resolve(),
        state_dir=Path(args.state_dir).expanduser().resolve(),
        usb_bundle=_resolve_usb_bundle(args.usb_bundle),
        artifacts_dir=Path(args.artifacts_dir).expanduser().resolve(),
        run_name=args.run_name,
        boot_timeout=args.boot_timeout,
        save_screenshots=args.save_screenshots,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
