#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Real-CMU end-to-end integration test suite powered by open-connect-sim.

Runs an unmodified ``make release`` USB installer bundle against stock Mazda Connect
firmware (real ARMv7 Opera 12, real ``jciMMUI``, real ``wayland-viv-compositor``,
real ``sm``, real BusyBox ``tcpsvd``, and unmodified freestanding ARMv7 Open Connect
ELFs) inside the native ``open-connect-sim`` simulator:

  Phase 1: Stock boot & cold USB install (exact 19 OEM SHA-256 pins + Opera dialog).
  Phase 2: Post-install boot, NVRAM & listener verification, Settings UI toggle
           (Opera -> BusyBox tcpsvd -> ARMv7 ``api`` saving ``base=1``).
  Phase 3: ``Startup optimizations`` activation on reboot (``ffx01`` read-ahead 4 KiB
           + ``vui-hold.so`` staging) and real ARMv7 ``ignition`` ACC-off / QuickStart
           resume state transitions.
  Phase 4: Installed USB re-plug (``OC_USB_OFFER_V1`` maintenance dialog) & clean
           uninstall back to exact stock ``/usr/bin/autostart`` SHA-256.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import struct
import sys
import tempfile
import time
import zlib
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]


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


def _body_hash(cmu) -> str:
    """Hash framebuffer pixels below the 80px status bar (ignores clock ticks & SBN toasts)."""
    with tempfile.TemporaryDirectory(prefix="oc-sim-body-") as td:
        frame = Path(td) / "frame.png"
        cmu.screenshot(frame)
        return _png_body_hash(frame.read_bytes())


def _wait_for_body_change(cmu, prev_hash: str, *, timeout: float = 25.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cur = _body_hash(cmu)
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


def run_suite(
    *,
    sim_dir: Path,
    state_dir: Path,
    usb_bundle: Path,
    artifacts_dir: Path,
    run_name: str,
    boot_timeout: float,
) -> dict[str, object]:
    if str(sim_dir) not in sys.path:
        sys.path.insert(0, str(sim_dir))

    from cmu_sim.harness import SimHarness  # noqa: PLC0415

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    t_start = time.monotonic()
    summary: dict[str, object] = {
        "usb_bundle": str(usb_bundle),
        "state_dir": str(state_dir),
        "phases": {},
    }

    with SimHarness.native(
        state_dir=str(state_dir),
        run_name=run_name,
        headless=True,
        auto_agree=True,
        writable_rootfs=True,
        ready_timeout=boot_timeout,
        failure_artifact_dir=artifacts_dir / "failures",
    ) as cmu:
        # Phase 1: Stock boot + Cold USB Install
        assert cmu.disclaimer_seen, "Expected stock Disclaimer screen on initial boot"
        r_stock_sha = cmu.exec("openssl dgst -sha256 < /usr/bin/autostart")
        assert r_stock_sha.returncode == 0, f"Failed to hash stock autostart: {r_stock_sha.output}"
        stock_autostart_sha = r_stock_sha.output.strip()
        print(f"[phase 1] Stock boot OK (autostart={stock_autostart_sha})", flush=True)

        cmu.insert_usb(usb_bundle, slot="sda1")
        h0 = _body_hash(cmu)
        r_usb = cmu.trigger_usb_autoupdate("sda1")
        assert r_usb.returncode == 0, f"USB autoupdate failed: {r_usb.output}"
        _wait_for_body_change(cmu, h0, timeout=25.0)
        cmu.wait_for_screen_settle(quiet_sec=0.8, timeout=10.0)
        cmu.screenshot(artifacts_dir / "01-install-dialog.png")

        # Select "Install" (button2: cw + select)
        cmu.key("cw")
        time.sleep(0.4)
        cmu.key("select")
        assert cmu.wait_for_reboot_request(timeout=90.0), "USB installer did not request reboot"
        summary["phases"]["cold_usb_install"] = "ok"
        print("[phase 1] Cold USB install completed & requested reboot", flush=True)

        # Phase 2: Post-install boot + Settings toggle (Opera -> tcpsvd -> ARMv7 api)
        cmu.eject_usb("sda1")
        cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)

        r_nv = cmu.exec("cat /sys/class/nvram/nv-config/keys/lvds_speed_restriction")
        assert r_nv.returncode == 0 and r_nv.output.strip() == "disable", (
            f"Expected NVRAM lvds_speed_restriction=disable, got: {r_nv.output!r}"
        )
        rec1 = _read_record_fields(cmu)
        assert rec1[1] == "active" and rec1[9] == "2", f"Unexpected post-install record: {rec1}"

        deadline = time.monotonic() + 25.0
        listener_info = ""
        while time.monotonic() < deadline:
            r_l = cmu.exec("test -f /tmp/open-connect/listener && cat /tmp/open-connect/listener")
            if r_l.returncode == 0 and r_l.output.strip():
                listener_info = r_l.output.strip()
                break
            time.sleep(0.5)
        assert listener_info, "Settings listener /tmp/open-connect/listener did not start"
        print(
            f"[phase 2] Installed boot OK (NVRAM=disable, budget={rec1[9]}, "
            f"listener={listener_info})",
            flush=True,
        )

        # Wait for "Open Connect installed" completion dialog and open Settings
        time.sleep(3.5)
        cmu.screenshot(artifacts_dir / "02-installed-complete.png")

        n_list = _count_log(cmu, "template transition complete for List2Tmplt")
        cmu.key("cw")
        time.sleep(0.4)
        cmu.key("select")
        _wait_new_log(cmu, "template transition complete for List2Tmplt", n_list, timeout=20.0)
        cmu.wait_for_screen_settle(quiet_sec=1.0, timeout=10.0)
        cmu.screenshot(artifacts_dir / "03-settings-open.png")

        # Toggle "Startup optimizations" (row 2: cw, cw, select) and confirm "Enable" (cw, select)
        h_pre = _body_hash(cmu)
        cmu.key("cw")
        time.sleep(0.3)
        cmu.key("cw")
        time.sleep(0.3)
        cmu.key("select")
        _wait_for_body_change(cmu, h_pre, timeout=10.0)
        cmu.wait_for_screen_settle(quiet_sec=0.5, timeout=5.0)
        cmu.screenshot(artifacts_dir / "04-enable-startup-opt.png")
        cmu.key("cw")
        time.sleep(0.3)
        cmu.key("select")

        deadline = time.monotonic() + 20.0
        saved_cfg = ""
        while time.monotonic() < deadline:
            r_cfg = cmu.exec(
                "cat /tmp/mnt/data_persist/open-connect/snapshots/*/config 2>/dev/null || true"
            )
            if "base=1" in r_cfg.output:
                saved_cfg = r_cfg.output.strip()
                break
            time.sleep(0.5)
        assert "base=1" in saved_cfg, (
            f"Expected base=1 after enabling Startup optimizations, got: {saved_cfg!r}"
        )
        cmu.wait_for_screen_settle(quiet_sec=0.8, timeout=5.0)
        cmu.screenshot(artifacts_dir / "05-settings-toggled.png")
        summary["phases"]["settings_ui_and_api"] = "ok"
        print("[phase 2] Verified live Settings UI -> tcpsvd -> ARMv7 api saved base=1", flush=True)

        # Phase 3: Reboot into base=1 + verify ignition ACC-off & QuickStart resume
        cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
        rec2 = _read_record_fields(cmu)
        assert rec2[1] == "active" and rec2[9] == "2", f"Unexpected base=1 boot record: {rec2}"
        r_base = cmu.exec(
            "head -n 1 /sys/devices/virtual/block/ffx01/queue/read_ahead_kb && "
            "test -e /tmp/open-connect/vui-hold.so"
        )
        assert r_base.returncode == 0 and r_base.output.strip() == "4", (
            f"Expected base=1 read_ahead_kb=4 + vui-hold.so, got: {r_base.output!r}"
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
            "[phase 3] Verified base=1 (read_ahead_kb=4, vui-hold.so) & ignition ACC-off/resume",
            flush=True,
        )

        # Phase 4: Installed USB re-plug (OC_USB_OFFER_V1) -> Uninstall -> Stock restored
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            r_l2 = cmu.exec("test -f /tmp/open-connect/listener && cat /tmp/open-connect/listener")
            if r_l2.returncode == 0 and r_l2.output.strip():
                break
            time.sleep(0.5)
        else:
            raise AssertionError("Settings listener did not start after base=1 reboot")

        cmu.insert_usb(usb_bundle, slot="sda1")
        h3 = _body_hash(cmu)
        r_usb2 = cmu.trigger_usb_autoupdate("sda1")
        assert r_usb2.returncode == 0, f"Installed USB re-plug failed: {r_usb2.output}"
        _wait_for_body_change(cmu, h3, timeout=30.0)
        cmu.wait_for_screen_settle(quiet_sec=1.0, timeout=10.0)
        cmu.screenshot(artifacts_dir / "06-usb-replug-dialog.png")

        r_offer = cmu.exec("cat /tmp/open-connect/usb-runtime/offer 2>&1 || true")
        assert "|" in r_offer.output, (
            f"Expected OC_USB_OFFER_V1 offer file on USB re-plug, got: {r_offer.output!r}"
        )

        # Select "Uninstall" (button3: cw, cw, select)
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
            "test ! -e /tmp/mnt/data_persist/open-connect/record && "
            "openssl dgst -sha256 < /usr/bin/autostart"
        )
        assert r_chk.returncode == 0, f"Post-uninstall verification failed: {r_chk.output!r}"
        assert r_chk.output.strip() == stock_autostart_sha, (
            f"Post-uninstall autostart SHA mismatch: {r_chk.output.strip()!r} "
            f"vs stock {stock_autostart_sha!r}"
        )
        cmu.screenshot(artifacts_dir / "07-post-uninstall-home.png")
        summary["phases"]["usb_replug_and_uninstall"] = "ok"
        print("[phase 4] Verified OC_USB_OFFER_V1 re-plug & clean uninstall to stock", flush=True)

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
        help="Directory to write screenshots, failure logs, and summary.json.",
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
    args = parser.parse_args()

    run_suite(
        sim_dir=Path(args.sim_dir).expanduser().resolve(),
        state_dir=Path(args.state_dir).expanduser().resolve(),
        usb_bundle=_resolve_usb_bundle(args.usb_bundle),
        artifacts_dir=Path(args.artifacts_dir).expanduser().resolve(),
        run_name=args.run_name,
        boot_timeout=args.boot_timeout,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
