#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Real-CMU end-to-end integration test suite powered by open-connect-sim.

Runs an unmodified ``make release`` USB installer bundle against stock Mazda Connect
firmware (real ARMv7 Opera 12, real ``jciMMUI``, real ``wayland-viv-compositor``,
real ``sm``, real BusyBox ``tcpsvd``, and unmodified freestanding ARMv7 Open Connect
ELFs) inside the native ``open-connect-sim`` simulator.

Suites (``--suite lifecycle|features|all|screenshots``; ``all`` runs ``lifecycle`` + ``features``):

  ``lifecycle``:
    Phase 1: Stock boot & cold USB install with ``open-connect.prefs`` preset (#130:
             ``warning=0``, ``wireless=1``; exact 19 OEM SHA-256 pins + Opera dialog).
    Phase 2: Post-install boot verifying live ``warning=0`` Startup Disclaimer restoration
             (#287), ``wireless=1`` staging, NVRAM & listener verification, Settings UI
             toggles (``warning=0 -> 1`` & ``base=0 -> 1``), and real ``Apply changes`` ->
             ``Restart`` reboot trigger.
    Phase 3: ``early_wireless`` (``base=1`` + ``wireless=1`` + ``warning=1``): live Disclaimer
             suppression, exact ``ffx01`` ``read_ahead_kb == "4"`` without
             ``base_read_ahead_unavailable``, ``vui-hold.so`` / ``v.xml`` /
             inlined ``logDefaults.__global__ = "warn";`` / ``COMMON_LOG_LEVEL=Warn``,
             ``defer-gap2.sh`` / ``defer-nav.sh`` / ``open_connect_gap2`` / ``open_connect_nav``,
             real ``wireless.sh`` ``prepare_devmgr()`` execution against OEM pins &
             ``/tmp/devmgr_config_edit.xml`` (``wireless-applied == "1"``), real ARMv7
             ``ignition`` QuickStart resume clearing, full 3-strike boot-budget fallback to
             stock (``budget 2 -> 1 -> 0 -> stock`` + NVRAM rollback), and real-car door-open
             boot recovery (``ACC_Sense=0`` from boot: #289 budget renewal + #288 ``ignition``
             ``seen_on`` guard).
    Phase 4: Trigger-gated USB diagnostic log capture (``open-connect-log`` ->
             sanitized ``open-connect-diagnostics.txt``), installed USB re-plug via
             ``OC_USB_OFFER_V1`` (without legacy ``Opera.Navigate``), ``Cancel`` dismissal,
             ambiguous dual-USB ``.up`` trigger refusal (``sda1`` + ``sdb1``, #214),
             version-to-version USB ``Update`` (``vN -> vN.1`` preserving ``base=1``,
             ``wireless=1``, ``warning=1`` + cross-generation GC, #171/#185), and clean USB
             ``Uninstall`` restoring exact stock SHA-256s and directory listings.

  ``features``:
    Phase F1: Cold USB install (fresh defaults, no preset) with USB kept across reboot
              (verifying ``OCUSB1`` same-boot suppression), completion ``Done`` dismissal,
              preempted USB chooser re-queue across HomeScreen -> Settings -> HomeScreen
              (#286), and ``Reinstall``.
    Phase F2: Live Settings UI feature matrix (``touch=2`` ``touch-disable.so`` composition
              -> ``touch=3`` menus & nav, ``wireless`` round-trip ``0 -> 1 -> 0`` verifying
              ``sm-normal.conf`` WCP composition, ``carplayAutoshow=1``, ``carplayEnhanced=1``,
              ``carplayHd=1``, ``aaTouch=1``, ``aaWireless=1``, ``Audio sources``
              (``sourceOrder=1``, ``Pandora=0``, ``SiriusXM=0``), ``menuLoop=1``,
              ``holdScroll=1``), USB ``Backup & restore`` (``Export preferences`` -> mutate ->
              ``Import preferences``), ``Developer options`` (ephemeral ECDSA
              ``open-connect.pub`` import via guest ``ssh-keygen``, ``SSH`` validating
              ``/etc/passwd -> /config-mfg/passwd``, and ``UART``), ``About`` dialog, and
              ``Apply changes`` -> ``Restart``.
    Phase F3: Verification of all staged runtime artifacts (``open_connect_nng`` /
              ``nng-ready``, ``aa.so``, ``aa-touch.on``, ``aa-wireless.on``, ``aa-nms.so``,
              ``aa-tcp.so``, ``aap_service`` wrapper,
              ``open_connect_wireless`` / ``wireless.sh`` execution + ``wireless-device.awk``,
              ``carplay.js`` + ``data-boot`` UUID, ``blmjcicarplay.so``, ``carplay-touch.so``,
              ``carplayd`` wrapper, ``blm_ira_pandora`` disabled, SiriusXM omitted, UI
              concealment list + ``reorderSources``, glibc 2.13 dynamic-link checks including
              ``touch-disable.so``, ``unlockSpeed()``, ``installNav()``, ``sshd_config``,
              ``runlogin``), live Opera 12 DOM/JS runtime probes (``ocCarPlay.loaded == 7``,
              ``unlockSpeed()``, ``reorderSources()``, UI concealment, ``_ocMenuLoop``, live
              ``ocCarPlay`` ``SelectCarPlay`` auto-show dispatch / disconnect re-arm / user
              cancel, and live ``NoteOnUseData`` auto-accept for ``carplay`` & ``androidauto``,
              #281/#300), plus simulated power-loss interrupted transaction recovery
              (``startup-hook.sh`` -> ``install --boot-recover``).
    Phase F4: Manual Home -> Settings -> ``SystemTab`` -> ``Open Connect`` navigation using
              live ``menuLoop=1`` wrap-around + live ``List2Ctrl`` ``holdScroll``/``_ocListLoop``
              Opera probe, and in-UI Settings ``Uninstall`` (no USB) restoring exact stock
              SHA-256s and pristine ``/usr/bin`` & ``/etc/ssh`` listings.

  ``screenshots`` (explicit opt-in; excluded from ``all``):
    Cold-installs an unmodified release bundle on stock firmware, verifies fresh-install
    defaults, and walks every Settings row/submenu via Commander Dial events to capture
    all 23 native 800x480 guide PNGs plus a SHA-256 ``manifest.json`` under
    ``<artifacts-dir>/guide/``.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
OFFER_RE = re.compile(r"^(session-[a-zA-Z0-9]{6})\|([a-f0-9]{32})$")
PROBE_REQ_RE = re.compile(r"^GET /p\?([a-zA-Z0-9_=,:;.-]+) HTTP/1\.[01]\r?$")
STOCK_FILES = (
    "/usr/bin/autostart",
    "/usr/bin/runlogin",
    "/etc/ssh/sshd_config",
    "/config-mfg/passwd",
)
PRISTINE_DIRS = (
    "/usr/bin",
    "/etc/ssh",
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


def _png_dimensions(png_bytes: bytes) -> tuple[int, int]:
    """Validate PNG header and return (width, height) from the IHDR chunk."""
    if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n") or len(png_bytes) < 24:
        raise ValueError("Invalid PNG header")
    length, ctype = struct.unpack(">I4s", png_bytes[8:16])
    if ctype != b"IHDR" or length < 13:
        raise ValueError(f"Expected IHDR chunk, got {ctype!r} (len={length})")
    width, height = struct.unpack(">II", png_bytes[16:24])
    return width, height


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


def _read_active_snapshot_file(cmu, filename: str) -> tuple[list[str], str]:
    rec = _read_record_fields(cmu)
    res = cmu.exec(f"cat /tmp/mnt/data_persist/open-connect/snapshots/{rec[5]}/{filename}")
    if res.returncode != 0:
        return rec, ""
    return rec, res.output


def _wait_snapshot_config(
    cmu,
    expected_lines: tuple[str, ...],
    *,
    prev_snap: str | None = None,
    require_restart: bool = False,
    timeout: float = 20.0,
) -> tuple[list[str], str]:
    deadline = time.monotonic() + timeout
    last_rec: list[str] = []
    last_cfg = ""
    while time.monotonic() < deadline:
        rec, cfg = _read_active_snapshot_file(cmu, "config")
        last_rec, last_cfg = rec, cfg
        lines = set(cfg.splitlines())
        if (
            (prev_snap is None or rec[5] != prev_snap)
            and (not require_restart or rec[12] == "restart")
            and all(item in lines for item in expected_lines)
        ):
            return rec, cfg
        time.sleep(0.4)
    raise AssertionError(
        f"Timed out waiting for snapshot config {expected_lines!r}; "
        f"rec={last_rec!r}, cfg={last_cfg!r}"
    )


def _wait_snapshot_access(
    cmu,
    *,
    key_present: bool | None = None,
    uart: str | None = None,
    ssh: str | None = None,
    timeout: float = 25.0,
) -> tuple[list[str], list[str]]:
    deadline = time.monotonic() + timeout
    last_rec: list[str] = []
    last_acc: list[str] = []
    while time.monotonic() < deadline:
        rec, raw = _read_active_snapshot_file(cmu, "access")
        last_rec = rec
        fields = raw.strip().split("|") if raw.strip() else []
        last_acc = fields
        if len(fields) >= 3:
            ok_key = key_present is None or ((fields[2] != "-") == key_present)
            ok_uart = uart is None or fields[0] == uart
            ok_ssh = ssh is None or fields[1] == ssh
            if ok_key and ok_uart and ok_ssh:
                return rec, fields
        time.sleep(0.4)
    raise AssertionError(
        f"Timed out waiting for snapshot access (key_present={key_present}, uart={uart}, "
        f"ssh={ssh}); rec={last_rec!r}, access={last_acc!r}"
    )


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
        "done; "
        "for f in "
        "/tmp/open-connect/runtime/service.log "
        "/tmp/open-connect/usb-runtime/service.log; do "
        'echo "=== $f (tail -n 40) ==="; '
        'if [ -f "$f" ]; then tail -n 40 "$f"; else echo ABSENT; fi; '
        "done"
    )
    try:
        res = cmu.exec(cmd, timeout=10.0)
        scrubbed = re.sub(r"\b[a-f0-9]{32}\b", "<token>", res.output)
        print(f"[diag] Open Connect state on failure:\n{scrubbed}", file=sys.stderr, flush=True)
    except Exception as exc:
        print(f"[diag] Unable to collect Open Connect state: {exc}", file=sys.stderr, flush=True)


def _wait_lock_free(cmu, lock_path: str, *, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = cmu.exec(f"/bin/busybox flock -n {lock_path} true")
        if res.returncode == 0:
            return
        time.sleep(0.25)
    raise AssertionError(f"Lock {lock_path} remained held after {timeout:.1f}s")


def _wait_ocusb_trailer(cmu, *, pattern: str = r"<!-- OCUSB1\|", timeout: float = 25.0) -> str:
    deadline = time.monotonic() + timeout
    last_out = ""
    while time.monotonic() < deadline:
        res = cmu.exec("tail -n 5 /tmp/open-connect/feature/index.html")
        last_out = res.output
        if res.returncode == 0 and re.search(pattern, last_out):
            return last_out
        time.sleep(0.3)
    raise AssertionError(
        f"Timed out waiting for {pattern!r} in /tmp/open-connect/feature/index.html: {last_out!r}"
    )


def _wait_completion_dialog(
    cmu,
    poll_frame: Path,
    *,
    ocusb_pattern: str = r"<!-- OCUSB1\|",
    timeout: float = 25.0,
) -> tuple[str, str]:
    """Deterministically wait for the first-boot 'Open Connect installed' completion dialog."""
    _ = poll_frame
    listener_info = _wait_listener(cmu, timeout=timeout)
    ocusb_tail = _wait_ocusb_trailer(cmu, pattern=ocusb_pattern, timeout=timeout)
    wait_ms = int(min(timeout - 6.0, 18.0) * 1000)
    dlg_probe = _eval_opera_probe(
        cmu,
        f"var t0=Date.now(),tm=null,fin=0,lim={wait_ms};"
        "function chk(){"
        "var fw=window.framework;"
        "if(fw&&fw.common&&fw.common._openConnectDialog){"
        "fin=1;if(tm)clearInterval(tm);done('dlg=1');return;"
        "}"
        "if(Date.now()-t0>lim){fin=1;if(tm)clearInterval(tm);done('dlg=0');}"
        "}"
        "chk();if(!fin)tm=setInterval(chk,100);",
        timeout=max(timeout, 25.0),
        async_mode=True,
    )
    assert dlg_probe.get("dlg") == "1", (
        f"Timed out waiting for completion _openConnectDialog: {dlg_probe!r}"
    )
    cmu.wait_for_screen_settle(quiet_sec=0.5, timeout=5.0)
    return listener_info, ocusb_tail


def _dismiss_ok_dialog_after_usb_task(cmu, poll_frame: Path, h_progress: str) -> None:
    """Wait for api lock release and progress->OK transition before dismissing OK."""
    _wait_lock_free(cmu, "/tmp/open-connect/lock", timeout=20.0)
    # Wait for progress dialog to transition to the OK result dialog (if still showing progress).
    try:
        _wait_for_body_change(cmu, h_progress, poll_frame, timeout=10.0)
    except TimeoutError:
        pass
    cmu.wait_for_screen_settle(quiet_sec=0.6, timeout=6.0)
    h_ok = _body_hash(cmu, poll_frame)
    cmu.key("select")
    _wait_for_body_change(cmu, h_ok, poll_frame, timeout=10.0)
    cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)


def _maybe_shot(cmu, save_screenshots: bool, path: Path) -> None:
    if save_screenshots:
        cmu.screenshot(path)


def _step_keys(cmu, key: str, count: int, *, delay: float = 0.25) -> None:
    for _ in range(count):
        cmu.key(key)
        time.sleep(delay)


def _step_row(cmu, key: str, poll_frame: Path, count: int = 1) -> None:
    """Step Commander Dial focus one row at a time, verifying each framebuffer change."""
    for _ in range(count):
        h_before = _body_hash(cmu, poll_frame)
        cmu.key(key)
        _wait_for_body_change(cmu, h_before, poll_frame, timeout=10.0)
        cmu.wait_for_screen_settle(quiet_sec=0.35, timeout=5.0)


def _probe_visible_page_text(
    cmu,
    expected_slugs: tuple[str, ...],
    *,
    check_body: bool = False,
) -> dict[str, str]:
    """Verify Open Connect Settings DOM contains all expected normalized text slugs."""
    for slug in expected_slugs:
        assert re.fullmatch(r"[a-z0-9_]+", slug), f"Invalid expected slug: {slug!r}"
    checks = "&&".join(f"s.indexOf('{slug}')>=0" for slug in expected_slugs) or "true"
    text_expr = (
        "(document.body?(document.body.textContent||document.body.innerText||''):'')"
        if check_body
        else (
            "(function(){"
            "var p=fw&&fw._currTmpltInstance&&fw._currTmpltInstance.divElt&&"
            "fw._currTmpltInstance.divElt.parentNode;"
            "var vis=null;"
            "if(p){for(var i=0;i<p.children.length;i++){"
            "var el=p.children[i];"
            "if(el&&el.style&&el.style.display!=='none'){vis=el;}"
            "}}"
            "return vis?(vis.textContent||vis.innerText||''):'';"
            "})()"
        )
    )
    js = (
        "var fw=window.framework;"
        "var open=fw&&fw.common&&typeof fw.common._openConnectPage==='function'?1:0;"
        "var dlg=fw&&fw.common&&fw.common._openConnectDialog?1:0;"
        f"var raw={text_expr};"
        "var s=raw.toLowerCase().replace(/[^a-z0-9]+/g,'_');"
        f"var ok=({checks})?1:0;"
        "return 'open='+open+';dlg='+dlg+';ok='+ok+';len='+s.length;"
    )
    return _eval_opera_probe(cmu, js, timeout=15.0)


def _snap_guide_png(
    cmu,
    guide_dir: Path,
    filename: str,
    manifest: list[dict[str, object]],
    *,
    expect_slugs: tuple[str, ...] = (),
    expect_dialog: bool = False,
) -> Path:
    """Settle display, verify live Opera DOM, capture native 800x480 PNG, and record metadata."""
    cmu.wait_for_screen_settle(quiet_sec=0.6, timeout=8.0)
    if expect_slugs or expect_dialog:
        probe = _probe_visible_page_text(cmu, expect_slugs, check_body=expect_dialog)
        assert probe.get("open") == "1", f"Open Connect Settings not open for {filename}: {probe!r}"
        assert probe.get("ok") == "1", (
            f"Expected DOM slugs {expect_slugs!r} not visible for {filename}: {probe!r}"
        )
        expected_dlg = "1" if expect_dialog else "0"
        assert probe.get("dlg") == expected_dlg, (
            f"Expected dialog={expected_dlg} for {filename}: {probe!r}"
        )
    out_path = guide_dir / filename
    cmu.screenshot(out_path)
    raw = out_path.read_bytes()
    dims = _png_dimensions(raw)
    assert dims == (800, 480), f"Expected 800x480 PNG for {filename}, got {dims}"
    sha256 = hashlib.sha256(raw).hexdigest()
    manifest.append(
        {
            "file": filename,
            "width": dims[0],
            "height": dims[1],
            "bytes": len(raw),
            "sha256": sha256,
        }
    )
    print(
        f"[screenshots] Captured {filename} (800x480, {len(raw)} bytes, sha256={sha256[:12]})",
        flush=True,
    )
    return out_path


def _confirm_dialog_button2(cmu, poll_frame: Path, *, trigger: bool = True) -> None:
    """Open (optional) a 2-button confirmation dialog and confirm button2 (cw + select)."""
    if trigger:
        h_before = _body_hash(cmu, poll_frame)
        cmu.key("select")
        _wait_for_body_change(cmu, h_before, poll_frame, timeout=10.0)
        cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
    cmu.key("cw")
    time.sleep(0.3)
    cmu.key("select")


def _open_submenu(cmu, poll_frame: Path) -> None:
    h_before = _body_hash(cmu, poll_frame)
    cmu.key("select")
    _wait_for_body_change(cmu, h_before, poll_frame, timeout=10.0)
    cmu.wait_for_screen_settle(quiet_sec=0.5, timeout=5.0)


def _leave_submenu(cmu, poll_frame: Path) -> None:
    h_before = _body_hash(cmu, poll_frame)
    cmu.key("back")
    _wait_for_body_change(cmu, h_before, poll_frame, timeout=10.0)
    cmu.wait_for_screen_settle(quiet_sec=0.5, timeout=5.0)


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


def _snapshot_guest_dirs(cmu, dirs: tuple[str, ...]) -> dict[str, list[str]]:
    listings: dict[str, list[str]] = {}
    for d in dirs:
        res = cmu.exec(f"ls -1A {d}")
        assert res.returncode == 0, f"Failed to list {d}: {res.output!r}"
        entries = sorted(line for line in res.output.splitlines() if line)
        assert entries, f"Unexpected empty directory listing for {d}"
        listings[d] = entries
    return listings


def _assert_clean_stock_post_uninstall(
    cmu,
    stock_hashes: dict[str, str],
    stock_listings: dict[str, list[str]],
) -> None:
    assert cmu.disclaimer_seen, "Expected stock Disclaimer screen to return after uninstall"
    r_chk = cmu.exec(
        "test ! -e /usr/bin/open-connect-boot-select && "
        "test ! -e /sys/class/nvram/nv-config/keys/lvds_speed_restriction && "
        "test ! -e /tmp/mnt/data_persist/open-connect && "
        "test ! -e /tmp/open-connect"
    )
    assert r_chk.returncode == 0, f"Post-uninstall leftover state found: {r_chk.output!r}"
    r_find = cmu.exec("find /tmp/mnt/data_persist -maxdepth 2 -name '*open-connect*'")
    assert r_find.returncode == 0 and not r_find.output.strip(), (
        f"Unexpected Open Connect remnants in data_persist (rc={r_find.returncode}): "
        f"{r_find.output!r}"
    )
    post_hashes = _hash_guest_files(cmu, STOCK_FILES)
    assert post_hashes == stock_hashes, (
        f"Post-uninstall stock file SHA mismatch: {post_hashes!r} vs {stock_hashes!r}"
    )
    post_listings = _snapshot_guest_dirs(cmu, PRISTINE_DIRS)
    assert post_listings == stock_listings, (
        f"Post-uninstall directory listing drift: {post_listings!r} vs {stock_listings!r}"
    )


def _generate_ephemeral_ecdsa_pub(out_path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="oc-ephemeral-key-") as td:
        key_base = Path(td) / "id_ecdsa"
        subprocess.check_call(
            ["ssh-keygen", "-q", "-t", "ecdsa", "-b", "256", "-N", "", "-f", str(key_base)]
        )
        out_path.write_text(key_base.with_suffix(".pub").read_text())


def _make_bumped_usb_bundle(src_bundle: Path, dst_bundle: Path) -> str:
    """Copy a release USB bundle with a bumped VERSION and recomputed files.sha256."""
    shutil.copytree(src_bundle, dst_bundle)
    pkg_dir = dst_bundle / "open-connect"
    orig_manifest = (pkg_dir / "files.sha256").read_bytes()
    ver_path = pkg_dir / "VERSION"
    orig_ver = ver_path.read_text(encoding="utf-8").strip()
    new_ver = f"{orig_ver}.1"
    assert len(new_ver) <= 62, f"Bumped VERSION exceeds 62-char cap: {new_ver!r}"
    ver_path.write_text(f"{new_ver}\n", encoding="utf-8")
    rows: list[str] = []
    for entry in sorted(pkg_dir.iterdir(), key=lambda p: p.name):
        if entry.name == "files.sha256" or entry.is_symlink() or not entry.is_file():
            continue
        digest = hashlib.sha256(entry.read_bytes()).hexdigest()
        rows.append(f"{digest}  {entry.name}\n")
    manifest_bytes = "".join(rows).encode("utf-8")
    assert manifest_bytes != orig_manifest, "Bumped VERSION did not change USB files.sha256"
    (pkg_dir / "files.sha256").write_bytes(manifest_bytes)
    return new_ver


def _eval_opera_probe(
    cmu,
    js_body: str,
    *,
    port: int = 18899,
    timeout: float = 20.0,
    async_mode: bool = False,
) -> dict[str, str]:
    """Execute an ES5 probe inside live Opera 12 and return clean-room k=v results."""
    port_hex = f"{port:04X}"
    if async_mode:
        js_uri = (
            "javascript:void(setTimeout(function(){"
            "var sent=false;"
            "function send(s){"
            "if(sent)return;sent=true;"
            "var x=new XMLHttpRequest();"
            f"x.open('GET','http://127.0.0.1:{port}/p?'+String(s),true);"
            "x.send(null);"
            "}"
            f"try{{(function(done){{{js_body}}})(send);}}catch(e){{send('err=1');}}"
            "},0))"
        )
    else:
        js_uri = (
            "javascript:void((function(){"
            "var x=new XMLHttpRequest();"
            "try{"
            f"var r=(function(){{{js_body}}})();"
            f"x.open('GET','http://127.0.0.1:{port}/p?'+String(r),true);"
            "}catch(e){"
            f"x.open('GET','http://127.0.0.1:{port}/p?err=1',true);"
            "}"
            "x.send(null);"
            "})())"
        )
    wait_iters = max(1, int(max(1.0, timeout - 5.0) * 5))
    nav_arg = shlex.quote(f"string:{js_uri}")
    cmd = (
        "rm -f /tmp/.oc-probe /tmp/.oc-probe.tmp /tmp/.oc-probe.sh || exit 1\n"
        "cat <<'OCEOF' > /tmp/.oc-probe.sh || exit 1\n"
        "#!/bin/sh\n"
        "IFS= read -r req || exit 0\n"
        "printf '%s\\n' \"$req\" > /tmp/.oc-probe.tmp && "
        "mv /tmp/.oc-probe.tmp /tmp/.oc-probe\n"
        "printf 'HTTP/1.1 204 No Content\\r\\n"
        "Access-Control-Allow-Origin: *\\r\\nConnection: close\\r\\n\\r\\n'\n"
        "OCEOF\n"
        "chmod 700 /tmp/.oc-probe.sh || exit 1\n"
        f"/bin/busybox tcpsvd -E -c 1 127.0.0.1 {port} /tmp/.oc-probe.sh >/dev/null 2>&1 &\n"
        "pid=$!\n"
        'trap \'kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; '
        "rm -f /tmp/.oc-probe /tmp/.oc-probe.tmp /tmp/.oc-probe.sh' EXIT\n"
        "trap 'exit 1' HUP INT TERM\n"
        "i=0; while [ $i -lt 30 ]; do "
        f"grep -q ' 0100007F:{port_hex} 00000000:0000 0A ' /proc/net/tcp && break; "
        "/bin/busybox usleep 100000 2>/dev/null || /bin/busybox sleep 1; i=$((i+1)); done\n"
        f"grep -q ' 0100007F:{port_hex} 00000000:0000 0A ' /proc/net/tcp || exit 1\n"
        "dbus-send --address=unix:path=/tmp/dbus_hmi_socket --type=method_call "
        "--print-reply --reply-timeout=5000 "
        "--dest=com.jci.OPERA_IHU_PRIMARY /com/jci/OPERA_IHU_PRIMARY "
        f"com.jci.opera_IHU_PRIMARY.Navigate {nav_arg} >/dev/null 2>&1 || exit 1\n"
        f"i=0; while [ $i -lt {wait_iters} ]; do "
        "[ -f /tmp/.oc-probe ] && break; "
        "/bin/busybox usleep 200000 2>/dev/null || /bin/busybox sleep 1; i=$((i+1)); done\n"
        "[ -f /tmp/.oc-probe ] && cat /tmp/.oc-probe"
    )
    res = cmu.exec(cmd, timeout=timeout)
    assert res.returncode == 0, f"Opera live probe failed (rc={res.returncode})"
    first_line = res.output.splitlines()[0].strip() if res.output.strip() else ""
    m = PROBE_REQ_RE.match(first_line)
    assert m is not None, f"Unexpected Opera probe response (len={len(first_line)})"
    out: dict[str, str] = {}
    for pair in m.group(1).split(";"):
        if not pair:
            continue
        assert "=" in pair, f"Malformed Opera probe item: {pair!r}"
        k, v = pair.split("=", 1)
        out[k] = v
    assert "err" not in out, f"Opera live probe threw JS exception: {out!r}"
    return out


def _cold_usb_install(
    cmu,
    usb_bundle: Path,
    poll_frame: Path,
    artifacts_dir: Path,
    save_screenshots: bool,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    assert cmu.disclaimer_seen, "Expected stock Disclaimer screen on initial boot"
    stock_hashes = _hash_guest_files(cmu, STOCK_FILES)
    assert all(v != "ABSENT" for v in stock_hashes.values()), (
        f"Missing stock baseline file(s): {stock_hashes!r}"
    )
    stock_listings = _snapshot_guest_dirs(cmu, PRISTINE_DIRS)
    print(
        f"[install] Stock boot OK (autostart={stock_hashes['/usr/bin/autostart']})",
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
    _confirm_dialog_button2(cmu, poll_frame, trigger=False)
    assert cmu.wait_for_reboot_request(timeout=90.0), "USB installer did not request reboot"
    print("[install] Cold USB install completed & requested reboot", flush=True)
    return stock_hashes, stock_listings


def _run_lifecycle_suite(
    *,
    sim_harness_cls,
    state_dir: Path,
    usb_bundle: Path,
    artifacts_dir: Path,
    run_name: str,
    boot_timeout: float,
    save_screenshots: bool,
) -> dict[str, str]:
    phases: dict[str, str] = {}
    with (
        tempfile.TemporaryDirectory(prefix="oc-sim-poll-") as poll_td,
        sim_harness_cls.native(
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
            # Phase 1: Stock boot + Cold USB Install with open-connect.prefs preset (#130)
            # Preset sets warning=0 (restoring stock Startup Disclaimer on Boot 1, #287) and
            # wireless=1 (exercising factory-wireless pin validation + early_wireless in Phase 3).
            usb_preset_dir = Path(poll_td) / "usb-with-preset"
            shutil.copytree(usb_bundle, usb_preset_dir)
            (usb_preset_dir / "open-connect.prefs").write_text(
                "OCPREFS1\nwarning=0\nwireless=1\n",
                encoding="utf-8",
            )
            stock_hashes, stock_listings = _cold_usb_install(
                cmu, usb_preset_dir, poll_frame, artifacts_dir, save_screenshots
            )
            phases["cold_usb_install_with_preset"] = "ok"

            # Phase 2: Post-install boot (warning=0 live Disclaimer #287 + wireless=1 preset) +
            #          Settings toggles (warning=0 -> 1 & base=0 -> 1) + "Apply changes" reboot
            cmu.eject_usb("sda1")
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=True)
            assert cmu.disclaimer_seen, (
                "Expected stock Startup Disclaimer to appear on Boot 1 with warning=0 preset (#287)"
            )

            listener_info, _ocusb = _wait_completion_dialog(cmu, poll_frame, timeout=25.0)
            r_nv = cmu.exec("cat /sys/class/nvram/nv-config/keys/lvds_speed_restriction")
            assert r_nv.returncode == 0 and r_nv.output.strip() == "disable", (
                f"Expected NVRAM lvds_speed_restriction=disable, got: {r_nv.output!r}"
            )
            rec1, cfg1 = _read_active_snapshot_file(cmu, "config")
            assert rec1[1] == "active" and rec1[9] == "2" and rec1[12] == "installed", (
                f"Unexpected post-install record: {rec1}"
            )
            assert {"warning=0", "wireless=1", "base=0", "touch=1"}.issubset(
                set(cfg1.splitlines())
            ), f"Cold-install open-connect.prefs preset (#130) not applied: {cfg1!r}"
            r_p2_stage = cmu.exec(
                "test ! -e /tmp/open-connect/feature/uia.so && "
                "test -f /tmp/open-connect/feature/wireless.on && "
                "test -f /tmp/open-connect/feature/wireless-device.awk && "
                "test ! -e /tmp/open-connect/feature/defer-gap2.sh && "
                "test ! -e /tmp/open-connect/feature/defer-nav.sh"
            )
            assert r_p2_stage.returncode == 0, (
                f"Unexpected Boot 1 preset staging state: {r_p2_stage.output!r}"
            )
            print(
                f"[phase 2] Installed boot OK (preset warning=0 Disclaimer seen + wireless=1, "
                f"NVRAM=disable, budget={rec1[9]}, listener={listener_info})",
                flush=True,
            )
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "02-installed-complete.png")

            n_list = _count_log(cmu, "template transition complete for List2Tmplt")
            _confirm_dialog_button2(cmu, poll_frame, trigger=False)
            _wait_new_log(cmu, "template transition complete for List2Tmplt", n_list, timeout=20.0)
            cmu.wait_for_screen_settle(quiet_sec=1.0, timeout=10.0)
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "03-settings-open.png")

            # Row 1: "Startup disclaimer" (cw x1 from row 0) -> "Skip" (warning=0 -> 1)
            _step_keys(cmu, "cw", 1, delay=0.3)
            _open_submenu(cmu, poll_frame)
            _step_keys(cmu, "cw", 1, delay=0.3)
            cmu.key("select")
            rec_warn, _ = _wait_snapshot_config(
                cmu,
                ("warning=1", "wireless=1"),
                prev_snap=rec1[5],
                require_restart=True,
                timeout=20.0,
            )
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _leave_submenu(cmu, poll_frame)

            # Row 2: "Startup optimizations" (cw x1 from row 1) -> confirm "Enable" (base=1)
            _step_keys(cmu, "cw", 1, delay=0.3)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_after, _cfg = _wait_snapshot_config(
                cmu,
                ("base=1", "warning=1", "wireless=1"),
                prev_snap=rec_warn[5],
                require_restart=True,
                timeout=20.0,
            )
            assert rec_after[9] == "3", (
                f"Expected Settings save to refresh budget=3, got {rec_after}"
            )
            cmu.wait_for_screen_settle(quiet_sec=0.8, timeout=5.0)
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "05-settings-toggled.png")

            # Scroll from row 2 ("Startup optimizations") down 7 rows to row 9 ("Apply changes")
            _step_keys(cmu, "cw", 7, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            assert cmu.wait_for_reboot_request(timeout=30.0), (
                "Settings 'Apply changes' -> 'Restart' did not request reboot"
            )
            phases["settings_ui_and_apply_changes"] = "ok"
            print(
                "[phase 2] Verified live warning=0 Disclaimer (#287), Settings UI saved "
                "warning=1 & base=1 (early_wireless), & 'Apply changes' triggered reboot",
                flush=True,
            )

            # Phase 3a: Reboot into early_wireless (base=1 + wireless=1 + warning=1, budget 3 -> 2)
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
            assert not cmu.disclaimer_seen, (
                "Expected warning=0 -> 1 toggle to suppress Startup Disclaimer on reboot (#287)"
            )
            home_ctx = _eval_opera_probe(
                cmu,
                "var t0=Date.now(),tm=null,fin=0;"
                "function chk(){"
                "try{"
                "var fw=window.framework;"
                "var a=(fw&&fw.getCurrentApp&&fw.getCurrentApp())||'none';"
                "var c=(fw&&fw.getCurrCtxtId&&fw.getCurrCtxtId())||'none';"
                "if((a==='system'&&c==='HomeScreen')||c==='Disclaimer'||Date.now()-t0>15000){"
                "fin=1;if(tm)clearInterval(tm);done('app='+a+';ctxt='+c);"
                "}"
                "}catch(e){fin=1;if(tm)clearInterval(tm);done('err=1');}"
                "}"
                "chk();if(!fin)tm=setInterval(chk,150);",
                timeout=25.0,
                async_mode=True,
            )
            assert home_ctx.get("app") == "system" and home_ctx.get("ctxt") == "HomeScreen", (
                f"Expected warning=1 to bypass Disclaimer directly to system/HomeScreen (#287), "
                f"got: {home_ctx!r}"
            )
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
                "test -L /tmp/open-connect/feature/uia.so && "
                "test -f /tmp/open-connect/feature/defer-gap2.sh && "
                "test -f /tmp/open-connect/feature/defer-nav.sh && "
                "/bin/sh -n /tmp/open-connect/feature/defer-gap2.sh && "
                "/bin/sh -n /tmp/open-connect/feature/defer-nav.sh && "
                "test -f /tmp/open-connect/feature/wireless.on && "
                "test -f /tmp/open-connect/feature/wireless-device.awk && "
                "test -f /tmp/open-connect/feature/carplay-touch.so && "
                "test -x /tmp/open-connect/feature/carplayd && "
                "grep -Fq 'name=\"open_connect_gap2\"' /tmp/open-connect/feature/sm.conf && "
                "grep -Fq 'name=\"open_connect_nav\"' /tmp/open-connect/feature/sm.conf && "
                "grep -Fq 'name=\"open_connect_wireless\"' /tmp/open-connect/feature/sm.conf && "
                'awk \'/name="jciUSBMGR"/{f=1;next} f&&/<\\/service>/{exit 1} '
                'f&&/<dependency type="service" value="jciBLMSettings"\\/>/{ok=1;exit 0} '
                "END{exit !ok}' /tmp/open-connect/feature/sm.conf && "
                "grep -Fq 'logDefaults.__global__ = \"warn\";' /tmp/open-connect/feature/index.html && "
                "cat /tmp/common/log/settings.txt"
            )
            assert r_stage.returncode == 0 and r_stage.output.strip() == "COMMON_LOG_LEVEL=Warn", (
                f"Expected early_wireless staging + COMMON_LOG_LEVEL=Warn, got: {r_stage.output!r}"
            )
            r_reg = cmu.exec(
                f"wl_file=/tmp/mnt/data_persist/open-connect/composed/{rec2[3]}/wl128x-fw-4-sr.bin && "
                'flavor=$(grep "^JCI_SW_FLAVOR=" /jci/version.ini) && '
                "dab=$(grep -F 'name=\"jciDAB\"' /tmp/open-connect/feature/sm.conf) && "
                'wl_out=$(openssl dgst -sha256 < "$wl_file") && wl_sha=${wl_out##* } && '
                'case "$flavor" in '
                "  *cmu150_NA*) "
                '    echo "$dab" | grep -Fq \'autorun="no"\' && '
                "    ! grep -Fq 'name=\"dab\"' /tmp/open-connect/feature/mmui.xml && "
                "    grep -Fq 'stitcher,dab,tv,aharadio,dvd' /tmp/open-connect/feature/index.html && "
                "    test ! -e /tmp/open-connect/feature/vui-plugins/vui_plugin_dab.so && "
                "    test ! -e /tmp/open-connect/feature/vui-plugins/vui_plugin_dab.xml && "
                '    test "$wl_sha" = "1cb87e0f8635c235f281569b8396569b57f7fc59f5f32cd6a0618a873862b5dc" ;; '
                "  *cmu150_EU*) "
                '    echo "$dab" | grep -Fq \'autorun="yes"\' && '
                "    grep -Fq 'name=\"dab\"' /tmp/open-connect/feature/mmui.xml && "
                "    ! grep -Fq 'stitcher,dab,tv' /tmp/open-connect/feature/index.html && "
                "    grep -Fq 'stitcher,tv,aharadio,dvd' /tmp/open-connect/feature/index.html && "
                "    test -f /tmp/open-connect/feature/vui-plugins/vui_plugin_dab.so && "
                "    test -f /tmp/open-connect/feature/vui-plugins/vui_plugin_dab.xml && "
                "    test ! -e /tmp/open-connect/feature/vui-plugins/vui_plugin_xmaudio.so && "
                "    test ! -e /tmp/open-connect/feature/vui-plugins/vui_plugin_xmaudio.xml && "
                "    test ! -e /tmp/open-connect/feature/vui-plugins/vui_plugin_xmdata.so && "
                "    test ! -e /tmp/open-connect/feature/vui-plugins/vui_plugin_xmdata.xml && "
                '    test "$wl_sha" = "1cb87e0f8635c235f281569b8396569b57f7fc59f5f32cd6a0618a873862b5dc" ;; '
                "  *cmu150_ADR*) "
                '    echo "$dab" | grep -Fq \'autorun="yes"\' && '
                "    grep -Fq 'name=\"dab\"' /tmp/open-connect/feature/mmui.xml && "
                "    ! grep -Fq 'stitcher,dab,tv' /tmp/open-connect/feature/index.html && "
                "    grep -Fq 'stitcher,tv,aharadio,dvd' /tmp/open-connect/feature/index.html && "
                "    test -f /tmp/open-connect/feature/vui-plugins/vui_plugin_dab.so && "
                "    test -f /tmp/open-connect/feature/vui-plugins/vui_plugin_dab.xml && "
                "    test ! -e /tmp/open-connect/feature/vui-plugins/vui_plugin_xmaudio.so && "
                "    test ! -e /tmp/open-connect/feature/vui-plugins/vui_plugin_xmaudio.xml && "
                "    test ! -e /tmp/open-connect/feature/vui-plugins/vui_plugin_xmdata.so && "
                "    test ! -e /tmp/open-connect/feature/vui-plugins/vui_plugin_xmdata.xml && "
                '    test "$wl_sha" = "56830be3a72bcd018853076e32e1131e1478912b37951269d6d65488a3f46c6c" ;; '
                "  *) exit 1 ;; "
                "esac && "
                'for p in /tmp/open-connect/feature/vui-plugins/*; do test -f "$p" || exit 1; done && '
                "echo REGION_OK"
            )
            assert r_reg.returncode == 0 and r_reg.output.strip() == "REGION_OK", (
                f"Regional DAB/VUI check failed: {r_reg.output!r}"
            )

            # Execute real wireless.sh prepare_devmgr() against real stock OEM SHA-256 pins
            # (/etc/devmgr_config_master.xml, libjcimod_eem.so, libdevicemanager.so) and a
            # VBS-rendered /tmp/devmgr_config_edit.xml -> asserts wireless-applied == "1"!
            r_wcp_sh = cmu.exec(
                "trap 'rm -f /tmp/devmgr_config_edit.xml' EXIT\n"
                "trap 'exit 1' HUP INT TERM\n"
                "rm -f /tmp/devmgr_config_edit.xml /tmp/open-connect/feature/wireless-ready "
                "/tmp/open-connect/feature/wireless-ack /tmp/open-connect/feature/wireless-go "
                "/tmp/open-connect/feature/wireless-original.xml "
                "/tmp/open-connect/feature/wireless-new.xml "
                "/tmp/open-connect/feature/wireless-applied "
                "/tmp/open-connect/feature/wireless-applied.next || exit 1\n"
                "test -L /tmp/open-connect/feature/ap_profiles.xml && "
                "test -L /tmp/open-connect/feature/start_wifi.sh && "
                "grep -Fq '<beacon_int>40<' /tmp/open-connect/feature/ap_profiles.xml && "
                "grep -Fq 'ap_ch_is_dominant=1' /tmp/open-connect/feature/start_wifi.sh && "
                "grep -Fq 'wl12xx/elp_timeout' /tmp/open-connect/feature/start_wifi.sh || exit 1\n"
                "printf '%s\\n' "
                "'<config><name>NaviSupported</name><value>FALSE</value></config>' "
                "'<config><name>NaviCompId</name><value>0x5555</value></config>' "
                "'<config><name>bWifiSupport</name><value>FALSE</value></config>' "
                "'<config><name>bOOBSupport</name><value>FALSE</value></config>' "
                "'<config><name>NativeNaviSupported</name><value>FALSE</value></config>' "
                "'<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>' "
                "'<config><name>Other</name><value>KEEP</value></config>' "
                "> /tmp/devmgr_config_edit.xml && chmod 644 /tmp/devmgr_config_edit.xml && "
                "/bin/busybox sh /tmp/open-connect/feature/wireless.sh && "
                "test -f /tmp/open-connect/feature/wireless-ready && "
                "{ if test -d /tmp/open-connect-orig; then "
                "test -f /tmp/open-connect-orig/ap_profiles.xml && "
                "test -f /tmp/open-connect-orig/start_wifi.sh && "
                "grep -Fq '<beacon_int>40<' /jci/nms/ap_profiles.xml && "
                "grep -Fq 'ap_ch_is_dominant=1' /jci/scripts/start_wifi.sh && "
                "grep -Fq 'wl12xx/elp_timeout' /jci/scripts/start_wifi.sh && "
                "/bin/busybox sh -n /jci/scripts/start_wifi.sh; "
                "else test ! -e /tmp/open-connect-orig; fi; } && "
                "cat /tmp/open-connect/feature/wireless-applied && "
                "cat /tmp/devmgr_config_edit.xml"
            )
            assert r_wcp_sh.returncode == 0 and r_wcp_sh.output.splitlines() == [
                "1",
                "<config><name>NaviSupported</name><value>FALSE</value></config>",
                "<config><name>NaviCompId</name><value>0x5555</value></config>",
                "<config><name>bWifiSupport</name><value>TRUE</value></config>",
                "<config><name>bOOBSupport</name><value>TRUE</value></config>",
                "<config><name>NativeNaviSupported</name><value>FALSE</value></config>",
                "<config><name>uiIAPRestartChargingThreshold</name><value>101</value></config>",
                "<config><name>Other</name><value>KEEP</value></config>",
            ], f"wireless.sh prepare_devmgr() failed: {r_wcp_sh.output!r}"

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
            phases["base_opt_and_ignition"] = "ok"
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

            # Even on stock fallback, ignition must observe ACC=0 >= 3s to renew budget!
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

            # Next boot after clean ACC-off must automatically recover Open Connect + NVRAM
            # even on a real-car door-open boot where ACC_Sense=0 from millisecond 0 (#289)!
            # Stock Mazda stays in pre-ACC standby (screen off) while ACC_Sense=0, so boot
            # with wait_home=False, verify Open Connect recovery & #288 seen_on guard while
            # ACC_Sense stays 0, then raise ACC_Sense=1 (ignition ON) to bring up HomeScreen.
            cmu.session.reboot(
                wait_home=False,
                keep_usb=False,
                auto_agree=False,
                initial_acc=0,
            )
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                r_door_boot = cmu.exec(
                    "test -f /tmp/open-connect/selected && "
                    "test -f /tmp/open-connect/ignition.lock && "
                    "! /bin/busybox flock -n /tmp/open-connect/ignition.lock true"
                )
                if r_door_boot.returncode == 0:
                    break
                time.sleep(0.4)
            else:
                raise AssertionError(
                    "Open Connect boot-select/ignition did not settle on door-open ACC=0 boot"
                )
            rec_rec = _read_record_fields(cmu)
            assert rec_rec[1] == "active" and rec_rec[9] == "2", (
                f"Expected ACC-off door-open recovery to restore budget=2, got {rec_rec}"
            )
            r_rec = cmu.exec(
                "test -f /tmp/open-connect/selected && "
                "cat /sys/class/gpio/ACC_Sense/value && "
                "cat /sys/class/nvram/nv-config/keys/lvds_speed_restriction && "
                "cat /sys/devices/virtual/block/ffx01/queue/read_ahead_kb"
            )
            assert r_rec.returncode == 0 and r_rec.output.splitlines() == ["0", "disable", "4"], (
                f"Expected recovered Open Connect + ACC=0 + NVRAM=disable + read_ahead_kb=4, "
                f"got: {r_rec.output!r}"
            )
            # #288: ignition's seen_on guard must NOT record ACC-off while ACC has stayed 0
            # since boot (even past the 3s sustained-OFF threshold) until ACC transitions ON.
            # Also verify ignition.lock is held so the check cannot pass vacuously if ignition died.
            time.sleep(4.5)
            rec_door = _read_record_fields(cmu)
            assert rec_door[10] == "-", (
                f"ignition prematurely recorded ACC-off on door-open ACC=0 boot (#288): {rec_door}"
            )
            r_ig_alive = cmu.exec("! /bin/busybox flock -n /tmp/open-connect/ignition.lock true")
            assert r_ig_alive.returncode == 0, (
                "Expected ignition observer to remain alive holding ignition.lock on ACC=0 boot"
            )
            cmu.set_acc(1)
            if not cmu.session._home_ev.wait(timeout=15.0):
                # Virtual sysfs GPIO files do not deliver kernel POLLPRI edge interrupts to
                # stock system_mazda_my14; perform a normal ACC=1 reboot to reach HomeScreen.
                cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
                rec_post_door = _read_record_fields(cmu)
                assert rec_post_door[1] == "active" and rec_post_door[9] == "1", (
                    f"Expected active Open Connect (budget=1) after ACC=1 reboot: {rec_post_door}"
                )
            phases["three_strike_fallback_and_recovery"] = "ok"
            print(
                "[phase 3b] Verified 3-strike stock fallback (NVRAM rollback + Disclaimer), "
                "door-open ACC=0 recovery (#289), & ignition seen_on guard (#288)",
                flush=True,
            )

            # Phase 4: USB diag capture (#290) + OC_USB_OFFER_V1 Cancel + USB Uninstall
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

            # Verify #214 ambiguous dual-USB refusal via the real .up trigger filename
            cmu.eject_usb("sda1")
            time.sleep(0.5)
            up_files = list(usb_bundle.glob("*.up"))
            assert (
                len(up_files) == 1
                and up_files[0].stem.startswith("$(")
                and up_files[0].stem.endswith(")")
            ), f"Expected single $(...).up trigger in USB bundle, got {up_files!r}"
            up_inner = up_files[0].stem[2:-1]
            cmu.insert_usb(usb_bundle, slot="sda1")
            cmu.insert_usb(usb_bundle, slot="sdb1")
            r_both = cmu.exec(
                "test -f /tmp/mnt/sda1/open-connect/run.sh && "
                "test -f /tmp/mnt/sdb1/open-connect/run.sh"
            )
            assert r_both.returncode == 0, f"Both USB slots should be mounted: {r_both.output!r}"
            r_dual = cmu.exec(f"HOME=/root /bin/sh -c {shlex.quote(up_inner)}")
            assert r_dual.returncode == 1 and r_dual.output == "", (
                f"Dual-USB .up trigger should exit 1 silently when both sda1 and sdb1 match "
                f"(rc={r_dual.returncode}): {r_dual.output!r}"
            )
            r_dual_idle = cmu.exec(
                "test ! -e /tmp/open-connect/usb-runtime && "
                "test ! -e /tmp/open-connect/usb-listener"
            )
            assert r_dual_idle.returncode == 0, (
                "Refused dual-USB trigger unexpectedly launched a USB maintenance listener"
            )
            cmu.eject_usb("sdb1")
            cmu.eject_usb("sda1")
            time.sleep(0.4)

            # Version-to-version USB Update (vN -> vN.1, #171/#185): verify settings preservation
            # (base=1 + read_ahead_kb=4), new installed package SHA, VERSION bump, and GC!
            old_pkg_sha = _read_record_fields(cmu)[3]
            usb_update_dir = Path(poll_td) / "usb-update-v2"
            new_ver = _make_bumped_usb_bundle(usb_bundle, usb_update_dir)

            nav_before_upd = _count_log(cmu, "__ocUSBLoading")
            cmu.insert_usb(usb_update_dir, slot="sda1")
            h_upd = _body_hash(cmu, poll_frame)
            r_upd = cmu.trigger_usb_autoupdate("sda1")
            assert r_upd.returncode == 0, f"Update USB re-plug failed: {r_upd.output}"
            _wait_for_body_change(cmu, h_upd, poll_frame, timeout=30.0)
            cmu.wait_for_screen_settle(quiet_sec=1.0, timeout=10.0)
            _assert_offer_and_no_legacy_nav(cmu, nav_before_upd)

            # E2E repro (#378): CarPlay natively presenting on top while an active USB Update
            # is running must be reclaimed via Global.IntentHome so progress stays visible and
            # restart completes cleanly instead of stalling behind CarPlayUI (_browserShown=false).
            repro378_arm = _eval_opera_probe(
                cmu,
                "var fw=window.framework;"
                "window.__oc378={inj:0,rec:0,origSend:fw.sendEventToMmui,iv:null};"
                "fw.sendEventToMmui=function(u,ev){"
                "if(window.__oc378&&window.__oc378.inj&&!window.__oc378.rec&&u==='common'&&ev==='Global.IntentHome'){"
                "window.__oc378.rec=1;"
                "fw._browserShown=true;"
                "fw.routeMmuiMsg({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:89});"
                "fw.routeMmuiMsg({msgType:'focusStack',appIdList:[{id:'system'}]});"
                "return;"
                "}"
                "return window.__oc378.origSend.apply(this,arguments);"
                "};"
                "var t0=Date.now();"
                "window.__oc378.iv=setInterval(function(){"
                "var m=window.OpenConnectMaintenance;"
                "if(Date.now()-t0>20000){clearInterval(window.__oc378.iv);return;}"
                "if(m&&m.busy&&m.busy()&&!window.__oc378.inj){"
                "window.__oc378.inj=1;"
                "clearInterval(window.__oc378.iv);"
                "fw._browserShown=false;"
                "fw.routeMmuiMsg({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:88});"
                "fw.routeMmuiMsg({msgType:'focusStack',appIdList:[{id:'carplay'}]});"
                "}"
                "},25);"
                "return 'armed=1';",
                timeout=15.0,
            )
            assert repro378_arm.get("armed") == "1", (
                f"Failed to arm #378 CarPlay-over-upgrade probe: {repro378_arm!r}"
            )

            # button2 = "Update" (cw + select)
            _confirm_dialog_button2(cmu, poll_frame, trigger=False)
            assert cmu.wait_for_reboot_request(timeout=60.0), (
                "USB Update did not request reboot (stalled behind CarPlayUI? #378)"
            )
            repro378_res = _eval_opera_probe(
                cmu,
                "var s=window.__oc378||{};"
                "if(s.iv){clearInterval(s.iv);}"
                "if(s.origSend){window.framework.sendEventToMmui=s.origSend;}"
                "return 'inj='+(s.inj?1:0)+';rec='+(s.rec?1:0);",
                timeout=15.0,
            )
            assert repro378_res.get("inj") == "1" and repro378_res.get("rec") == "1", (
                f"Active USB Update did not reclaim screen from CarPlayUI (#378): {repro378_res!r}"
            )

            cmu.eject_usb("sda1")
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
            _wait_completion_dialog(cmu, poll_frame, timeout=25.0)
            rec_upd, upd_cfg = _read_active_snapshot_file(cmu, "config")
            new_pkg_sha = rec_upd[3]
            assert (
                rec_upd[1] == "active"
                and rec_upd[12] == "installed"
                and re.fullmatch(r"[a-f0-9]{64}", new_pkg_sha) is not None
                and new_pkg_sha != old_pkg_sha
            ), f"Expected active updated record with new pkg != {old_pkg_sha}, got {rec_upd}"
            assert {"base=1", "wireless=1", "warning=1"}.issubset(set(upd_cfg.splitlines())), (
                f"USB Update did not preserve base/wireless/warning (#171/#185): {upd_cfg!r}"
            )
            r_upd_chk = cmu.exec(
                f'test "$(cat /tmp/mnt/data_persist/open-connect/packages/{new_pkg_sha}/VERSION)" '
                f'= "{new_ver}" && '
                f'grep -Fq \'name="open-connect-version" content="{new_ver}"\' '
                "/tmp/open-connect/feature/index.html && "
                'test "$(cat /sys/devices/virtual/block/ffx01/queue/read_ahead_kb)" = 4 && '
                f"test -d /tmp/mnt/data_persist/open-connect/packages/{new_pkg_sha} && "
                f"test -d /tmp/mnt/data_persist/open-connect/composed/{new_pkg_sha} && "
                f"test -d /tmp/mnt/data_persist/open-connect/packages/{old_pkg_sha} && "
                f"test -d /tmp/mnt/data_persist/open-connect/composed/{old_pkg_sha}"
            )
            assert r_upd_chk.returncode == 0, (
                f"Post-Update version/base/pin verification failed: {r_upd_chk.output!r}"
            )

            # Dismiss post-Update completion dialog ("Done" = button1)
            h_upd_done = _body_hash(cmu, poll_frame)
            cmu.key("select")
            _wait_for_body_change(cmu, h_upd_done, poll_frame, timeout=15.0)
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                if _read_record_fields(cmu)[12] == "-":
                    break
                time.sleep(0.3)
            else:
                raise AssertionError(
                    f"Post-Update 'Done' did not clear notice: {_read_record_fields(cmu)}"
                )
            cmu.wait_for_screen_settle(quiet_sec=0.8, timeout=10.0)

            # Now that the new generation is booted and unpinned from RAM, verify real ARMv7
            # boot-select gc prunes old_pkg_sha while preserving new_pkg_sha.
            r_gc = cmu.exec(
                f"/tmp/mnt/data_persist/open-connect/packages/{new_pkg_sha}/boot-select gc / && "
                f"test -d /tmp/mnt/data_persist/open-connect/packages/{new_pkg_sha} && "
                f"test -d /tmp/mnt/data_persist/open-connect/composed/{new_pkg_sha} && "
                f"test ! -e /tmp/mnt/data_persist/open-connect/packages/{old_pkg_sha} && "
                f"test ! -e /tmp/mnt/data_persist/open-connect/composed/{old_pkg_sha}"
            )
            assert r_gc.returncode == 0, (
                f"Post-Update cross-generation package GC failed: {r_gc.output!r}"
            )

            # Single-USB re-plug and select "Uninstall" (button3: cw, cw, select)
            nav_before2 = _count_log(cmu, "__ocUSBLoading")
            cmu.insert_usb(usb_update_dir, slot="sda1")
            h4 = _body_hash(cmu, poll_frame)
            r_usb3 = cmu.trigger_usb_autoupdate("sda1")
            assert r_usb3.returncode == 0, f"Second USB re-plug failed: {r_usb3.output}"
            _wait_for_body_change(cmu, h4, poll_frame, timeout=30.0)
            cmu.wait_for_screen_settle(quiet_sec=1.0, timeout=10.0)
            _assert_offer_and_no_legacy_nav(cmu, nav_before2)

            _step_keys(cmu, "cw", 2, delay=0.3)
            cmu.key("select")
            assert cmu.wait_for_reboot_request(timeout=90.0), "Uninstall did not request reboot"

            cmu.eject_usb("sda1")
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=True)
            _assert_clean_stock_post_uninstall(cmu, stock_hashes, stock_listings)
            _maybe_shot(cmu, save_screenshots, artifacts_dir / "07-post-uninstall-home.png")
            phases["usb_diag_cancel_update_and_uninstall"] = "ok"
            print(
                "[phase 4] Verified USB diagnostics (#290), OC_USB_OFFER_V1 Cancel, dual-USB "
                f"refusal (#214), version Update (-> {new_ver} + base=1 preserved + GC), "
                "& clean Uninstall back to exact stock",
                flush=True,
            )
        except Exception:
            _dump_open_connect_diag(cmu)
            raise
    return phases


def _run_features_suite(
    *,
    sim_harness_cls,
    state_dir: Path,
    usb_bundle: Path,
    artifacts_dir: Path,
    run_name: str,
    boot_timeout: float,
    save_screenshots: bool,
) -> dict[str, str]:
    phases: dict[str, str] = {}
    with (
        tempfile.TemporaryDirectory(prefix="oc-sim-feat-") as poll_td,
        sim_harness_cls.native(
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
            # Phase F1: Cold USB install -> reboot with USB kept (OCUSB1 suppression) ->
            #           preempted HomeScreen USB re-queue (#286) -> Reinstall
            stock_hashes, stock_listings = _cold_usb_install(
                cmu, usb_bundle, poll_frame, artifacts_dir, save_screenshots
            )
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=True, auto_agree=False)
            # Wait deterministically for OCUSB1 trailer (1-1:<devnum>;) and completion dialog
            _wait_completion_dialog(
                cmu,
                poll_frame,
                ocusb_pattern=r"<!-- OCUSB1\|[^|]+\|1-1:[0-9]+; -->",
                timeout=25.0,
            )
            rec_installed = _read_record_fields(cmu)
            assert rec_installed[1] == "active" and rec_installed[12] == "installed", (
                f"Unexpected F1 post-install record: {rec_installed}"
            )

            # Dismiss "Open Connect installed" completion dialog via button1 ("Done")
            h_done = _body_hash(cmu, poll_frame)
            cmu.key("select")
            _wait_for_body_change(cmu, h_done, poll_frame, timeout=15.0)
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                if _read_record_fields(cmu)[12] == "-":
                    break
                time.sleep(0.3)
            else:
                raise AssertionError(
                    f"Completion 'Done' did not clear notice: {_read_record_fields(cmu)}"
                )
            cmu.wait_for_screen_settle(quiet_sec=0.8, timeout=10.0)

            # Re-triggering USB autoupdate on the SAME plugged-in devnum must be suppressed!
            ocusb_logs_before = _count_log(cmu, "OCUSB|")
            r_sup = cmu.trigger_usb_autoupdate("sda1")
            assert r_sup.returncode == 0, f"USB autoupdate trigger failed: {r_sup.output!r}"
            # Give forked session.sh a moment to acquire lock, then wait for clean exit
            time.sleep(0.5)
            _wait_lock_free(cmu, "/tmp/open-connect-usb.lock", timeout=20.0)
            r_no_offer = cmu.exec(
                "test ! -e /tmp/open-connect/usb-runtime && "
                "test ! -e /tmp/open-connect/usb-listener"
            )
            assert r_no_offer.returncode == 0, (
                "Same-boot USB drive should have been suppressed by OCUSB1 trailer!"
            )
            assert _count_log(cmu, "OCUSB|") == ocusb_logs_before, (
                "Same-boot suppressed USB unexpectedly emitted OCUSB| offer log!"
            )

            # Eject USB, navigate away from HomeScreen into Settings, re-insert USB (new devnum),
            # verify OC_USB_OFFER_V1 does not clobber Settings and re-queues onto HomeScreen (#286)!
            h_home_comm = _body_hash(cmu, poll_frame)
            cmu.eject_usb("sda1")
            time.sleep(0.5)
            n_set = _count_log(cmu, "template transition complete for List2Tmplt")
            _step_keys(cmu, "cw", 2, delay=0.4)
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            h_home_settings = _body_hash(cmu, poll_frame)
            cmu.key("select")
            _wait_new_log(cmu, "template transition complete for List2Tmplt", n_set, timeout=20.0)
            cmu.wait_for_screen_settle(quiet_sec=0.6, timeout=8.0)
            h_settings = _body_hash(cmu, poll_frame)

            nav_before = _count_log(cmu, "__ocUSBLoading")
            cmu.insert_usb(usb_bundle, slot="sda1")
            r_replug = cmu.trigger_usb_autoupdate("sda1")
            assert r_replug.returncode == 0, f"USB re-plug failed: {r_replug.output!r}"
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                if cmu.exec("test -f /tmp/open-connect/usb-runtime/offer").returncode == 0:
                    break
                time.sleep(0.3)
            else:
                raise AssertionError("Preempted USB re-plug did not publish usb-runtime/offer")
            _assert_offer_and_no_legacy_nav(cmu, nav_before)
            # Allow runtime.js backoff + maintenance.js load/XHRs to run and actively defer.
            time.sleep(3.0)
            assert _body_hash(cmu, poll_frame) == h_settings, (
                "USB chooser unexpectedly clobbered Settings screen while HomeScreen was preempted"
            )

            # Exit top-level Settings via Commander Back -> maintenance.js surfaces queued chooser!
            n_home = _count_log(cmu, "template transition complete for MainMenuTmplt")
            cmu.key("back")
            _wait_new_log(
                cmu, "template transition complete for MainMenuTmplt", n_home, timeout=20.0
            )
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                if _body_hash(cmu, poll_frame) not in (h_home_comm, h_home_settings, h_settings):
                    break
                time.sleep(0.3)
            else:
                raise AssertionError(
                    "Preempted USB chooser did not re-queue onto HomeScreen after returning (#286)"
                )
            cmu.wait_for_screen_settle(quiet_sec=0.8, timeout=10.0)

            # button2 = "Reinstall" (cw + select)
            _confirm_dialog_button2(cmu, poll_frame, trigger=False)
            assert cmu.wait_for_reboot_request(timeout=90.0), "Reinstall did not request reboot"
            phases["ocusb1_suppression_and_reinstall"] = "ok"
            print(
                "[phase F1] Verified OCUSB1 same-boot suppression, Done dismissal, HomeScreen "
                "USB re-queue (#286), & Reinstall",
                flush=True,
            )

            # Phase F2: Feature matrix + Backup & restore + Developer options (SSH/UART) via UI
            cmu.eject_usb("sda1")
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
            _wait_completion_dialog(cmu, poll_frame, timeout=25.0)
            rec_reinst, init_cfg = _read_active_snapshot_file(cmu, "config")
            assert rec_reinst[1] == "active" and rec_reinst[12] == "installed", (
                f"Expected fresh 'installed' notice after Reinstall, got {rec_reinst}"
            )
            init_lines = set(init_cfg.splitlines())
            assert {
                "aa-density=0",
                "carplay-autoshow=0",
                "carplay-enhanced=1",
                "aa-touch=1",
                "carplay-hd=0",
                "wireless=0",
                "aa-wireless=0",
                "source-order=0",
                "service.pandora=1",
                "service.siriusxm=1",
            }.issubset(init_lines), f"Unexpected post-install defaults: {init_cfg!r}"
            cur_snap = rec_reinst[5]

            # Open Settings from post-reinstall completion dialog ("Open settings" = button2)
            n_list = _count_log(cmu, "template transition complete for List2Tmplt")
            _confirm_dialog_button2(cmu, poll_frame, trigger=False)
            _wait_new_log(cmu, "template transition complete for List2Tmplt", n_list, timeout=20.0)
            cmu.wait_for_screen_settle(quiet_sec=1.0, timeout=10.0)

            # Row 0: Touchscreen -> touch=2 (verify touch-disable.so wiring) -> touch=3 (#297)
            _open_submenu(cmu, poll_frame)
            # Default touch=1 is focused; cw x1 moves 1 -> 2 ("Always disabled")
            _step_keys(cmu, "cw", 1, delay=0.3)
            cmu.key("select")
            rec_t, _ = _wait_snapshot_config(cmu, ("touch=2",), prev_snap=cur_snap, timeout=20.0)
            cur_snap = rec_t[5]
            _, td_sm = _read_active_snapshot_file(cmu, "sm-normal.conf")
            dev_lines = [line for line in td_sm.splitlines() if 'name="devices"' in line]
            assert (
                len(dev_lines) == 1
                and 'path="/tmp/open-connect/feature/touch-disable.so"' in dev_lines[0]
            ), f"Unexpected devices entry for touch=2: {dev_lines!r}"
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            # cw x1 moves 2 -> 3 ("Always enabled (menus & nav)")
            _step_keys(cmu, "cw", 1, delay=0.3)
            cmu.key("select")
            rec_t, _ = _wait_snapshot_config(cmu, ("touch=3",), prev_snap=cur_snap, timeout=20.0)
            cur_snap = rec_t[5]
            _leave_submenu(cmu, poll_frame)

            # Row 3: Apple CarPlay (cw x3 from row 0)
            _step_keys(cmu, "cw", 3, delay=0.25)
            _open_submenu(cmu, poll_frame)
            # Row 0: Wireless CarPlay (defaults to 0; round-trip 0 -> 1 -> 0 and inspect
            # the composed sm-normal.conf for WCP flags without extra reboots)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(cmu, ("wireless=1",), prev_snap=cur_snap, timeout=20.0)
            cur_snap = rec_t[5]
            _, wl_sm = _read_active_snapshot_file(cmu, "sm-normal.conf")
            for wl_needle in (
                'name="open_connect_wireless"',
                'display=filtered-touchscreen0, wcp"',
                'args="-interface dbus -wcp"',
            ):
                assert wl_needle in wl_sm, (
                    f"Missing {wl_needle!r} in wireless=1 composed sm-normal.conf"
                )
            blm_nms_lines = [line for line in wl_sm.splitlines() if 'name="blm_nms_svc"' in line]
            assert (
                len(blm_nms_lines) == 1
                and 'path="/jci/nms/blm_nms.so"' in blm_nms_lines[0]
                and 'args="wcp"' in blm_nms_lines[0]
            ), f"Unexpected blm_nms_svc entry for wireless=1: {blm_nms_lines!r}"
            assert "/tmp/open-connect/feature/aa-nms.so" not in wl_sm, (
                "aa-nms.so should not be wired when wireless=1"
            )
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(cmu, ("wireless=0",), prev_snap=cur_snap, timeout=20.0)
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            # Row 2: Show CarPlay on connection (cw x2 from row 0, skipping row 1 USB phone projection) -> Automatically show (confirm)
            _step_keys(cmu, "cw", 2, delay=0.25)
            _open_submenu(cmu, poll_frame)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(
                cmu, ("carplay-autoshow=1",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _leave_submenu(cmu, poll_frame)
            # Row 2: Enhanced CarPlay defaults to 1 (cw x1 from row 1); round-trip 1 -> 0 -> 1
            _step_keys(cmu, "cw", 1, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(
                cmu, ("carplay-enhanced=0",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(
                cmu, ("carplay-enhanced=1",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            # Row 3: High-resolution CarPlay (defaults to 0; cw x1 from row 2 -> enable)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(
                cmu, ("carplay-hd=1",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _leave_submenu(cmu, poll_frame)

            # Row 4: Android Auto (cw x1 from row 3)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _open_submenu(cmu, poll_frame)
            # Row 1: Wireless Android Auto (defaults to 0; cw x1 past row 0 Android Auto -> enable)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(
                cmu, ("aa-wireless=1",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            # Row 2: USB phone projection (#340; defaults to 0; cw x1 from row 1 -> Prefer wireless)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _open_submenu(cmu, poll_frame)
            _step_keys(cmu, "cw", 1, delay=0.25)
            cmu.key("select")
            rec_t, _ = _wait_snapshot_config(
                cmu, ("prefer-wireless=1",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _leave_submenu(cmu, poll_frame)
            # Row 3: Touchscreen (#299; defaults to 1; cw x1 from row 2 -> round-trip 1 -> 0 -> 1)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(cmu, ("aa-touch=0",), prev_snap=cur_snap, timeout=20.0)
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(cmu, ("aa-touch=1",), prev_snap=cur_snap, timeout=20.0)
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            # Row 4: Display density (#212; defaults to 0; cw x1 from row 3 -> Compact 120 DPI)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _open_submenu(cmu, poll_frame)
            _step_keys(cmu, "cw", 1, delay=0.25)
            cmu.key("select")
            rec_t, _ = _wait_snapshot_config(
                cmu, ("aa-density=1",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _leave_submenu(cmu, poll_frame)
            # Row 5: HUD navigation (defaults to 0; cw x1 from row 4 -> enable)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(cmu, ("hud-nav=1",), prev_snap=cur_snap, timeout=20.0)
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _leave_submenu(cmu, poll_frame)

            # Row 5: Audio sources (cw x1 from row 4)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _open_submenu(cmu, poll_frame)
            # Row 0: Source order -> Phone & media first (no confirm dialog)
            _open_submenu(cmu, poll_frame)
            _step_keys(cmu, "cw", 1, delay=0.25)
            cmu.key("select")
            rec_t, _ = _wait_snapshot_config(
                cmu, ("source-order=1",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _leave_submenu(cmu, poll_frame)
            # Row 1: Pandora (defaults to 1; cw x1 from row 0 -> disable)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(
                cmu, ("service.pandora=0",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            # Row 2: SiriusXM (defaults to 1; cw x1 from row 1 -> disable)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(
                cmu, ("service.siriusxm=0",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _leave_submenu(cmu, poll_frame)

            # Row 6: Commander Dial (cw x1 from row 5)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _open_submenu(cmu, poll_frame)
            # Row 0: Wrap-around menus & lists (menuLoop=1)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(
                cmu, ("menu-loop=1",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            # Row 1: Faster hold-scroll (holdScroll=1)
            _step_keys(cmu, "cw", 1, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            rec_t, _ = _wait_snapshot_config(
                cmu, ("hold-scroll=1",), prev_snap=cur_snap, timeout=20.0
            )
            cur_snap = rec_t[5]
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            _leave_submenu(cmu, poll_frame)

            # Row 7: Backup & restore (cw x1 from row 6)
            # Install a temporary Opera 12 List2Tmplt observer to verify submenu vs modal-action
            # hasCaret flags across Backup & restore, Developer options, and root Settings (#380).
            try:
                caret_spy = _eval_opera_probe(
                    cmu,
                    "var fw=window.framework;"
                    "if(!window.__ocOrigInst){"
                    "window.__ocOrigInstOwn=Object.prototype.hasOwnProperty.call(fw,'instantiateTemplate');"
                    "window.__ocOrigInst=fw.instantiateTemplate;"
                    "}"
                    "window.__ocLastListItems=null;"
                    "fw.instantiateTemplate=function(a,c,t,p){"
                    "if(t==='List2Tmplt'&&p&&p.List2Ctrl&&p.List2Ctrl.dataList&&p.List2Ctrl.dataList.items){"
                    "window.__ocLastListItems=p.List2Ctrl.dataList.items;"
                    "}"
                    "return window.__ocOrigInst.apply(this,arguments);"
                    "};"
                    "return 'armed=1';",
                    timeout=15.0,
                )
                assert caret_spy.get("armed") == "1", (
                    f"Failed to arm List2Tmplt caret spy: {caret_spy!r}"
                )
                cmu.insert_usb(None, slot="sda1", preset="empty")
                _step_keys(cmu, "cw", 1, delay=0.25)
                _open_submenu(cmu, poll_frame)
                backup_carets = _eval_opera_probe(
                    cmu,
                    "var it=window.__ocLastListItems||[];"
                    "var m={};for(var i=0;i<it.length;i++){m[String(it[i].appData)]=it[i].hasCaret?1:0;}"
                    "return 'n='+it.length+';exp='+(m.exportPrefs===undefined?'x':m.exportPrefs)+"
                    "';imp='+(m.importPrefs===undefined?'x':m.importPrefs);",
                    timeout=15.0,
                )
                assert backup_carets.get("exp") == "0" and backup_carets.get("imp") == "0", (
                    f"Backup & restore modal actions must not show submenu carets (#380): {backup_carets!r}"
                )
                # Row 0: Export preferences -> confirm -> wait for open-connect.prefs + lock release
                _confirm_dialog_button2(cmu, poll_frame, trigger=True)
                h_exp_prog = _body_hash(cmu, poll_frame)
                deadline = time.monotonic() + 20.0
                prefs_txt = ""
                while time.monotonic() < deadline:
                    r_pf = cmu.exec("cat /tmp/mnt/sda1/open-connect.prefs")
                    if r_pf.returncode == 0 and r_pf.output.strip():
                        prefs_txt = r_pf.output
                        break
                    time.sleep(0.4)
                assert prefs_txt, (
                    "Export preferences did not write /tmp/mnt/sda1/open-connect.prefs"
                )
                for expected_pref in (
                    "touch=3",
                    "wireless=0",
                    "carplay-autoshow=1",
                    "carplay-enhanced=1",
                    "carplay-hd=1",
                    "aa-density=1",
                    "aa-touch=1",
                    "aa-wireless=1",
                    "hud-nav=1",
                    "prefer-wireless=1",
                    "source-order=1",
                    "service.pandora=0",
                    "service.siriusxm=0",
                    "menu-loop=1",
                    "hold-scroll=1",
                    "base=0",
                ):
                    assert expected_pref in prefs_txt.splitlines(), (
                        f"Missing {expected_pref!r} in exported open-connect.prefs: {prefs_txt!r}"
                    )
                _dismiss_ok_dialog_after_usb_task(cmu, poll_frame, h_exp_prog)
                _leave_submenu(cmu, poll_frame)

                # Mutate Row 2 ("Startup optimizations", ccw x5 from row 7) to base=1, then restore via Import!
                _step_keys(cmu, "ccw", 5, delay=0.25)
                _confirm_dialog_button2(cmu, poll_frame, trigger=True)
                rec_t, _ = _wait_snapshot_config(cmu, ("base=1",), prev_snap=cur_snap, timeout=20.0)
                cur_snap = rec_t[5]
                cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)

                # Return to Row 7 ("Backup & restore", cw x5 from row 2) -> Row 1 ("Import preferences")
                _step_keys(cmu, "cw", 5, delay=0.25)
                _open_submenu(cmu, poll_frame)
                _step_keys(cmu, "cw", 1, delay=0.25)
                _confirm_dialog_button2(cmu, poll_frame, trigger=True)
                h_imp_prog = _body_hash(cmu, poll_frame)
                rec_t, _ = _wait_snapshot_config(
                    cmu,
                    (
                        "base=0",
                        "touch=3",
                        "wireless=0",
                        "carplay-autoshow=1",
                        "carplay-enhanced=1",
                        "carplay-hd=1",
                        "aa-density=1",
                        "aa-touch=1",
                        "aa-wireless=1",
                        "hud-nav=1",
                        "prefer-wireless=1",
                        "source-order=1",
                        "service.pandora=0",
                        "service.siriusxm=0",
                        "menu-loop=1",
                        "hold-scroll=1",
                    ),
                    prev_snap=cur_snap,
                    timeout=20.0,
                )
                cur_snap = rec_t[5]
                _dismiss_ok_dialog_after_usb_task(cmu, poll_frame, h_imp_prog)
                cmu.eject_usb("sda1")
                _leave_submenu(cmu, poll_frame)

                # Row 8: Developer options (cw x1 from row 7) -> Import public key + SSH + UART (#274)
                key_usb_dir = Path(poll_td) / "usb-key"
                key_usb_dir.mkdir()
                _generate_ephemeral_ecdsa_pub(key_usb_dir / "open-connect.pub")
                cmu.insert_usb(key_usb_dir, slot="sda1")

                _step_keys(cmu, "cw", 1, delay=0.25)
                _open_submenu(cmu, poll_frame)
                dev_carets = _eval_opera_probe(
                    cmu,
                    "var it=window.__ocLastListItems||[];"
                    "var m={};for(var i=0;i<it.length;i++){m[String(it[i].appData)]=it[i].hasCaret?1:0;}"
                    "return 'n='+it.length+"
                    "';uart='+(m.uart===undefined?'x':m.uart)+"
                    "';ssh='+(m.ssh===undefined?'x':m.ssh)+"
                    "';key='+(m['import']===undefined?'x':m['import'])+"
                    "';diag='+(m.exportDiag===undefined?'x':m.exportDiag);",
                    timeout=15.0,
                )
                assert (
                    dev_carets.get("uart") == "0"
                    and dev_carets.get("ssh") == "0"
                    and dev_carets.get("key") == "0"
                    and dev_carets.get("diag") == "0"
                ), (
                    f"Developer options modal actions must not show submenu carets (#380): {dev_carets!r}"
                )
                # Row 0=UART, Row 1=SSH (disabled until key imported), Row 2=Import public key.
                # Mazda List2Ctrl skips disabled items, so 1 cw from row 0 lands on row 2.
                _step_keys(cmu, "cw", 1, delay=0.25)
                _confirm_dialog_button2(cmu, poll_frame, trigger=True)
                h_key_prog = _body_hash(cmu, poll_frame)
                _wait_snapshot_access(cmu, key_present=True, timeout=25.0)
                _dismiss_ok_dialog_after_usb_task(cmu, poll_frame, h_key_prog)

                # Now SSH (row 1) is enabled! ccw x1 from row 2 -> row 1 (SSH)
                _step_keys(cmu, "ccw", 1, delay=0.25)
                _confirm_dialog_button2(cmu, poll_frame, trigger=True)
                _wait_snapshot_access(cmu, key_present=True, ssh="1", timeout=25.0)
                # Check /config-mfg/passwd before reboot resets ephemeral tmpfs
                assert (
                    _hash_guest_files(cmu, ("/config-mfg/passwd",))["/config-mfg/passwd"]
                    == stock_hashes["/config-mfg/passwd"]
                ), "SSH enablement unexpectedly altered /config-mfg/passwd"
                cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)

                # ccw x1 from row 1 -> row 0 (UART)
                _step_keys(cmu, "ccw", 1, delay=0.25)
                _confirm_dialog_button2(cmu, poll_frame, trigger=True)
                _wait_snapshot_access(cmu, key_present=True, ssh="1", uart="1", timeout=25.0)
                cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
                cmu.eject_usb("sda1")
                _leave_submenu(cmu, poll_frame)
                root_carets = _eval_opera_probe(
                    cmu,
                    "var it=window.__ocLastListItems||[];"
                    "var m={};for(var i=0;i<it.length;i++){m[String(it[i].appData)]=it[i].hasCaret?1:0;}"
                    "return 't0='+(m['0']===undefined?'x':m['0'])+"
                    "';t1='+(m['1']===undefined?'x':m['1'])+"
                    "';base='+(m.base===undefined?'x':m.base)+"
                    "';cp='+(m.carplay===undefined?'x':m.carplay)+"
                    "';aa='+(m.androidAuto===undefined?'x':m.androidAuto)+"
                    "';src='+(m.sources===undefined?'x':m.sources)+"
                    "';dial='+(m.dial===undefined?'x':m.dial)+"
                    "';bak='+(m.backup===undefined?'x':m.backup)+"
                    "';dev='+(m.developer===undefined?'x':m.developer)+"
                    "';rst='+(m.restart===undefined?'x':m.restart)+"
                    "';uni='+(m.uninstall===undefined?'x':m.uninstall)+"
                    "';abt='+(m.about===undefined?'x':m.about);",
                    timeout=15.0,
                )
                assert (
                    root_carets.get("t0") == "1"
                    and root_carets.get("t1") == "1"
                    and root_carets.get("base") == "0"
                    and root_carets.get("cp") == "1"
                    and root_carets.get("aa") == "1"
                    and root_carets.get("src") == "1"
                    and root_carets.get("dial") == "1"
                    and root_carets.get("bak") == "1"
                    and root_carets.get("dev") == "1"
                    and root_carets.get("rst") == "0"
                    and root_carets.get("uni") == "0"
                    and root_carets.get("abt") == "0"
                ), f"Root Settings submenu vs modal action carets mismatch (#380): {root_carets!r}"
            finally:
                try:
                    _eval_opera_probe(
                        cmu,
                        "var fw=window.framework;"
                        "if(window.__ocOrigInst){"
                        "if(window.__ocOrigInstOwn){fw.instantiateTemplate=window.__ocOrigInst;}"
                        "else{delete fw.instantiateTemplate;}"
                        "delete window.__ocOrigInst;"
                        "delete window.__ocOrigInstOwn;"
                        "}"
                        "delete window.__ocLastListItems;"
                        "return 'cleaned=1';",
                        timeout=10.0,
                    )
                except Exception:
                    pass

            # Row 11: About dialog (cw x3 from row 8 -> row 11) -> open & dismiss OK -> back to 9
            _step_keys(cmu, "cw", 3, delay=0.25)
            h_about = _body_hash(cmu, poll_frame)
            cmu.key("select")
            _wait_for_body_change(cmu, h_about, poll_frame, timeout=10.0)
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)
            h_about_open = _body_hash(cmu, poll_frame)
            cmu.key("select")
            _wait_for_body_change(cmu, h_about_open, poll_frame, timeout=10.0)
            cmu.wait_for_screen_settle(quiet_sec=0.4, timeout=5.0)

            # Row 9: Apply changes (ccw x2 from row 11) -> Restart
            _step_keys(cmu, "ccw", 2, delay=0.25)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            assert cmu.wait_for_reboot_request(timeout=30.0), (
                "Settings 'Apply changes' did not request reboot after feature matrix"
            )
            phases["feature_matrix_backup_and_dev_options"] = "ok"
            print(
                "[phase F2] Verified touch=2/3, Wireless CarPlay WCP composition, CarPlay "
                "auto-show/Enhanced/HD, aaTouch=1, aaWireless=1, Audio sources (sourceOrder, "
                "Pandora=0, SiriusXM=0), Commander Dial, Backup & restore, Developer options, "
                "& About dialog",
                flush=True,
            )

            # Phase F3: Verify staged feature artifacts + real --boot-recover power-loss recovery
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
            _wait_listener(cmu, timeout=25.0)
            rec_f3 = _read_record_fields(cmu)
            assert rec_f3[1] == "active" and rec_f3[9] == "2", f"Unexpected F3 record: {rec_f3}"

            # Note: SM unlinks ready_flag (/tmp/open-connect/feature/nng-ready) as soon as
            # open_connect_nng starts; verify SM started open_connect_nng (or invoke nng-speed.sh
            # directly against stock /jci/nng/NNG_debugging_OFF.ini) plus every staged artifact.
            feat_checks = (
                ("nng-speed.sh staged", "test -f /tmp/open-connect/feature/nng-speed.sh"),
                (
                    "cp-unlimited-ui.on staged",
                    "test -f /tmp/open-connect/feature/cp-unlimited-ui.on",
                ),
                ("stock NNG ini present", "test -f /jci/nng/NNG_debugging_OFF.ini"),
                ("aa.so staged", "test -f /tmp/open-connect/feature/aa.so"),
                (
                    "aa-density staged (120)",
                    'test -f /tmp/open-connect/feature/aa-density && test "$(cat /tmp/open-connect/feature/aa-density)" = "120"',
                ),
                ("aa-touch.on staged", "test -f /tmp/open-connect/feature/aa-touch.on"),
                ("aa-wireless.on staged", "test -f /tmp/open-connect/feature/aa-wireless.on"),
                ("hud-nav.on staged", "test -f /tmp/open-connect/feature/hud-nav.on"),
                ("aa-nms.so staged", "test -f /tmp/open-connect/feature/aa-nms.so"),
                ("aa-tcp.so staged", "test -f /tmp/open-connect/feature/aa-tcp.so"),
                ("aap_service wrapper staged", "test -x /tmp/open-connect/feature/aap_service"),
                ("usbmgr.so staged", "test -x /tmp/open-connect/feature/usbmgr.so"),
                (
                    "prefer-wireless-aa.on staged",
                    "test -f /tmp/open-connect/feature/prefer-wireless-aa.on",
                ),
                (
                    "prefer-wireless-cp.on absent",
                    "test ! -e /tmp/open-connect/feature/prefer-wireless-cp.on",
                ),
                (
                    "prefer-wireless-all.on absent",
                    "test ! -e /tmp/open-connect/feature/prefer-wireless-all.on",
                ),
                ("wireless.sh staged", "test -f /tmp/open-connect/feature/wireless.sh"),
                (
                    "wireless-device.awk staged",
                    "test -f /tmp/open-connect/feature/wireless-device.awk",
                ),
                (
                    "sm.conf devicemanager depends on open_connect_wireless",
                    'awk \'/name="devicemanager"/{f=1;next} f&&/<\\/service>/{exit 1} '
                    'f&&/<dependency type="service" value="open_connect_wireless"\\/>/{ok=1;exit 0} '
                    "END{exit !ok}' /tmp/open-connect/feature/sm.conf",
                ),
                ("ap_profiles.xml symlink", "test -L /tmp/open-connect/feature/ap_profiles.xml"),
                ("start_wifi.sh symlink", "test -L /tmp/open-connect/feature/start_wifi.sh"),
                (
                    "BdsConfiguration.xml symlink",
                    "test -L /tmp/open-connect/feature/BdsConfiguration.xml",
                ),
                ("jci-fw.sh symlink", "test -L /tmp/open-connect/feature/jci-fw.sh"),
                (
                    "wl128x-fw-4-sr.bin symlink + region sha256",
                    "test -L /tmp/open-connect/feature/wl128x-fw-4-sr.bin && "
                    "wl_out=$(openssl dgst -sha256 < /tmp/open-connect/feature/wl128x-fw-4-sr.bin) && "
                    'wl_sha=${wl_out##* } && flavor=$(grep "^JCI_SW_FLAVOR=" /jci/version.ini) && '
                    'case "$flavor" in '
                    '*cmu150_ADR*) test "$wl_sha" = "56830be3a72bcd018853076e32e1131e1478912b37951269d6d65488a3f46c6c" ;; '
                    '*cmu150_NA*|*cmu150_EU*) test "$wl_sha" = "1cb87e0f8635c235f281569b8396569b57f7fc59f5f32cd6a0618a873862b5dc" ;; '
                    "*) exit 1 ;; esac",
                ),
                ("wireless.on absent", "test ! -e /tmp/open-connect/feature/wireless.on"),
                ("carplay.js staged", "test -f /tmp/open-connect/feature/carplay.js"),
                ("warning.on staged", "test -f /tmp/open-connect/feature/warning.on"),
                ("blmjcicarplay.so staged", "test -f /tmp/open-connect/feature/blmjcicarplay.so"),
                ("carplay-dialog.so staged", "test -f /tmp/open-connect/feature/carplay-dialog.so"),
                ("carplay-touch.so staged", "test -f /tmp/open-connect/feature/carplay-touch.so"),
                ("carplayd wrapper staged", "test -f /tmp/open-connect/feature/carplayd"),
                (
                    "carplay.xml HD 1024px",
                    "grep -Fq 'widthPixel=\"1024\"' /tmp/open-connect/feature/carplay.xml",
                ),
                (
                    "sm.conf jciUSBMGR usbmgr.so + jciBLMSettings",
                    "grep -F 'name=\"jciUSBMGR\"' /tmp/open-connect/feature/sm.conf | "
                    "grep -Fq 'path=\"/tmp/open-connect/feature/usbmgr.so\"' && "
                    'awk \'/name="jciUSBMGR"/{f=1;next} f&&/<\\/service>/{exit 1} '
                    'f&&/<dependency type="service" value="jciBLMSettings"\\/>/{ok=1;exit 0} '
                    "END{exit !ok}' /tmp/open-connect/feature/sm.conf",
                ),
                (
                    "sm.conf open_connect_nng",
                    "grep -Fq 'name=\"open_connect_nng\"' /tmp/open-connect/feature/sm.conf",
                ),
                (
                    "sm.conf open_connect_wireless",
                    "grep -Fq 'name=\"open_connect_wireless\"' /tmp/open-connect/feature/sm.conf",
                ),
                (
                    "sm.conf aa.so",
                    "grep -Fq '/tmp/open-connect/feature/aa.so' /tmp/open-connect/feature/sm.conf",
                ),
                (
                    "sm.conf aap_service wrapper",
                    "grep -F 'name=\"aap_service\"' /tmp/open-connect/feature/sm.conf | "
                    "grep -Fq 'path=\"/tmp/open-connect/feature/aap_service\"'",
                ),
                (
                    "sm.conf blm_nms_svc aa-nms.so + wcp",
                    "grep -F 'name=\"blm_nms_svc\"' /tmp/open-connect/feature/sm.conf | "
                    "grep -F 'path=\"/tmp/open-connect/feature/aa-nms.so\"' | "
                    "grep -Fq 'args=\"wcp\"'",
                ),
                (
                    "sm.conf carplay-dialog.so",
                    "grep -Fq '/tmp/open-connect/feature/carplay-dialog.so' "
                    "/tmp/open-connect/feature/sm.conf",
                ),
                (
                    "sm.conf carplayd",
                    "grep -Fq '/tmp/open-connect/feature/carplayd' "
                    "/tmp/open-connect/feature/sm.conf",
                ),
                (
                    "sm.conf CarPlay priority",
                    "grep -Fq 'sched_priority=\"-15\"' /tmp/open-connect/feature/sm.conf",
                ),
                (
                    "sm.conf blm_ira_pandora disabled",
                    "grep -F 'name=\"blm_ira_pandora\"' /tmp/open-connect/feature/sm.conf | "
                    "grep -Fq 'autorun=\"no\"'",
                ),
                (
                    "sm.conf siriusxm omitted",
                    "! grep -Eq 'name=\"(jciSXMS|jciXMMGR|jcixm|jcixmad|jciXMDATA)\"' "
                    "/tmp/open-connect/feature/sm.conf",
                ),
                (
                    "index.html carplay.js tag",
                    "grep -Fq 'file:///tmp/open-connect/feature/carplay.js' "
                    "/tmp/open-connect/feature/index.html",
                ),
                (
                    "index.html data-boot UUID",
                    "grep -Eq "
                    "'data-boot=\"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\"' "
                    "/tmp/open-connect/feature/index.html",
                ),
                (
                    "index.html UI concealment list",
                    "grep -Fq '\"pandora,satradio,xmaudio,xmdata\"' "
                    "/tmp/open-connect/feature/index.html",
                ),
                (
                    "index.html reorderSources",
                    "grep -Fq 'function reorderSources(app)' /tmp/open-connect/feature/index.html",
                ),
                (
                    "index.html unlockSpeed",
                    "grep -Fq 'function unlockSpeed()' /tmp/open-connect/feature/index.html",
                ),
                (
                    "index.html _ocMenuLoop",
                    "grep -Fq '_ocMenuLoop' /tmp/open-connect/feature/index.html",
                ),
                (
                    "index.html holdScroll",
                    "grep -Fq 'autoscrollTier1Timeout = 1000;' "
                    "/tmp/open-connect/feature/index.html",
                ),
                (
                    "sshd_config key path",
                    "grep -Fq '/data_persist/open-connect/keys/' /etc/ssh/sshd_config",
                ),
            )
            for label, cmd in feat_checks:
                res = cmu.exec(cmd)
                assert res.returncode == 0, f"Feature check failed ({label}): {res.output!r}"

            # Exercise nng-speed.sh directly against real stock /jci/nng/NNG_debugging_OFF.ini
            r_nng = cmu.exec(
                "rm -f /tmp/open-connect/feature/nng-ready && "
                "/bin/busybox sh /tmp/open-connect/feature/nng-speed.sh && "
                "cat /tmp/open-connect/feature/nng-ready"
            )
            assert r_nng.returncode == 0 and r_nng.output.strip() == "ready", (
                f"nng-speed.sh execution failed: {r_nng.output!r}"
            )

            # Exercise wireless.sh directly in aa-wireless=1, wireless=0 mode with a real VBS-like
            # /tmp/devmgr_config_edit.xml fixture (verifies charging threshold=101 while keeping
            # bWifiSupport/bOOBSupport=FALSE, wireless-ready, and wireless-applied=0).
            r_wl = cmu.exec(
                "trap 'rm -f /tmp/devmgr_config_edit.xml' EXIT\n"
                "trap 'exit 1' HUP INT TERM\n"
                "rm -f /tmp/devmgr_config_edit.xml /tmp/open-connect/feature/wireless-ready "
                "/tmp/open-connect/feature/wireless-ack "
                "/tmp/open-connect/feature/wireless-go "
                "/tmp/open-connect/feature/wireless-original.xml "
                "/tmp/open-connect/feature/wireless-new.xml "
                "/tmp/open-connect/feature/wireless-applied.next && "
                "printf '%s\\n' "
                "'<config><name>NaviSupported</name><value>FALSE</value></config>' "
                "'<config><name>NaviCompId</name><value>0x5555</value></config>' "
                "'<config><name>bWifiSupport</name><value>FALSE</value></config>' "
                "'<config><name>bOOBSupport</name><value>FALSE</value></config>' "
                "'<config><name>NativeNaviSupported</name><value>FALSE</value></config>' "
                "'<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>' "
                "'<config><name>Other</name><value>KEEP</value></config>' "
                "> /tmp/devmgr_config_edit.xml && chmod 644 /tmp/devmgr_config_edit.xml && "
                "/bin/busybox sh /tmp/open-connect/feature/wireless.sh && "
                "test -f /tmp/open-connect/feature/wireless-ready && "
                "cat /tmp/open-connect/feature/wireless-applied && "
                "cat /tmp/devmgr_config_edit.xml"
            )
            assert r_wl.returncode == 0 and r_wl.output.splitlines() == [
                "0",
                "<config><name>NaviSupported</name><value>TRUE</value></config>",
                "<config><name>NaviCompId</name><value>21845</value></config>",
                "<config><name>bWifiSupport</name><value>FALSE</value></config>",
                "<config><name>bOOBSupport</name><value>FALSE</value></config>",
                "<config><name>NativeNaviSupported</name><value>FALSE</value></config>",
                "<config><name>uiIAPRestartChargingThreshold</name><value>101</value></config>",
                "<config><name>Other</name><value>KEEP</value></config>",
            ], f"wireless.sh aa-wireless-only execution failed: {r_wl.output!r}"

            # Verify wireless-device.awk with real ARMv7 BusyBox awk on VBS-rendered XML lines
            wl_awk = f"/tmp/mnt/data_persist/open-connect/packages/{rec_f3[3]}/wireless-device.awk"
            r_awk = cmu.exec(
                "printf '%s\\n' "
                "'<config><name>NaviSupported</name><value>FALSE</value></config>' "
                "'<config><name>NaviCompId</name><value>0x5555</value></config>' "
                "'<config><name>bWifiSupport</name><value>FALSE</value></config>' "
                "'<config><name>bOOBSupport</name><value>FALSE</value></config>' "
                "'<config><name>NativeNaviSupported</name><value>FALSE</value></config>' "
                "'<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>' "
                "'<config><name>Other</name><value>KEEP</value></config>' | "
                f"/bin/busybox awk -v wireless=1 -v hud_nav=1 -f {wl_awk}"
            )
            assert r_awk.returncode == 0 and r_awk.output.splitlines() == [
                "<config><name>NaviSupported</name><value>TRUE</value></config>",
                "<config><name>NaviCompId</name><value>21845</value></config>",
                "<config><name>bWifiSupport</name><value>TRUE</value></config>",
                "<config><name>bOOBSupport</name><value>TRUE</value></config>",
                "<config><name>NativeNaviSupported</name><value>FALSE</value></config>",
                "<config><name>uiIAPRestartChargingThreshold</name><value>101</value></config>",
                "<config><name>Other</name><value>KEEP</value></config>",
            ], f"wireless-device.awk wireless=1 hud_nav=1 transform failed: {r_awk.output!r}"
            r_awk0 = cmu.exec(
                "printf '%s\\n' "
                "'<config><name>NaviSupported</name><value>FALSE</value></config>' "
                "'<config><name>NaviCompId</name><value>0x5555</value></config>' "
                "'<config><name>bWifiSupport</name><value>FALSE</value></config>' "
                "'<config><name>bOOBSupport</name><value>FALSE</value></config>' "
                "'<config><name>NativeNaviSupported</name><value>FALSE</value></config>' "
                "'<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>' "
                "'<config><name>Other</name><value>KEEP</value></config>' | "
                f"/bin/busybox awk -v wireless=0 -v hud_nav=0 -f {wl_awk}"
            )
            assert r_awk0.returncode == 0 and r_awk0.output.splitlines() == [
                "<config><name>NaviSupported</name><value>FALSE</value></config>",
                "<config><name>NaviCompId</name><value>0x5555</value></config>",
                "<config><name>bWifiSupport</name><value>FALSE</value></config>",
                "<config><name>bOOBSupport</name><value>FALSE</value></config>",
                "<config><name>NativeNaviSupported</name><value>FALSE</value></config>",
                "<config><name>uiIAPRestartChargingThreshold</name><value>101</value></config>",
                "<config><name>Other</name><value>KEEP</value></config>",
            ], f"wireless-device.awk wireless=0 hud_nav=0 transform failed: {r_awk0.output!r}"
            r_awk_bad = cmu.exec(
                "printf '%s\\n' "
                "'<config><name>NaviSupported</name><value>FALSE</value></config>' "
                "'<config><name>bWifiSupport</name><value>FALSE</value></config>' "
                "'<config><name>bOOBSupport</name><value>FALSE</value></config>' "
                "'<config><name>uiIAPRestartChargingThreshold</name><value>BAD</value></config>' | "
                f"/bin/busybox awk -v wireless=1 -v hud_nav=0 -f {wl_awk}"
            )
            assert r_awk_bad.returncode != 0, (
                "wireless-device.awk should fail on malformed line (bad=1 END guard)"
            )
            r_awk_nomode = cmu.exec(
                "printf '%s\\n' "
                "'<config><name>NaviSupported</name><value>FALSE</value></config>' "
                "'<config><name>bWifiSupport</name><value>FALSE</value></config>' "
                "'<config><name>bOOBSupport</name><value>FALSE</value></config>' "
                "'<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>' | "
                f"/bin/busybox awk -f {wl_awk}"
            )
            assert r_awk_nomode.returncode != 0, (
                "wireless-device.awk should fail without -v wireless and -v hud_nav"
            )

            # Live Opera 12 DOM/JS runtime verification (read-only ES5 probe against real OEM HMI):
            # proves ocCarPlay armed (loaded=7 + live boot UUID), unlockSpeed() blocks AtSpeed,
            # reorderSources() ranks media ahead of AM/FM, UI concealment traps pandora/siriusxm,
            # and MainMenuCtrl has _ocMenuLoop enabled.
            home_probe = _eval_opera_probe(
                cmu,
                "var fw=window.framework,cp=window.ocCarPlay;"
                "var tok=document.querySelector('meta[name=\"open-connect-token\"]');"
                "var boot=tok?tok.getAttribute('data-boot'):'';"
                "var cpOk=cp&&cp.loaded===7&&typeof cp.run==='function'?1:0;"
                "var spdOk=0;"
                "if(fw&&fw.common&&fw.common._atSpeed===false&&fw.common._messageTable&&"
                "!('Global.AtSpeed' in fw.common._messageTable)){"
                "fw.common._AtSpeedMsgHandler({params:{payload:{atSpeed:true}}});"
                "if(fw.common._atSpeed===false)spdOk=1;"
                "}"
                "var sys=fw&&fw.getAppInstance('system');"
                "var srcOk=0,hideOk=0,rnk=0,unr=0;"
                "if(sys&&typeof sys._buildEntertainmentDataList==='function'&&"
                "sys._masterEntertainmentDataList){"
                "var rk={CarPlayWifi:1,CarPlay:2,AndroidAuto:3,USB_A:4,USB_B:5,BTAudio:6};"
                "var dl=sys._buildEntertainmentDataList(),it=(dl&&dl.items)||[];"
                "var seenU=false,lastR=0,ord=true,hid=',pandora,satradio,xmaudio,xmdata,',lk=false;"
                "for(var i=0;i<it.length;i++){"
                "var d=it[i]&&it[i].appData,rv=d&&rk[d.audioSourceId];"
                "if(d&&d.appName&&hid.indexOf(','+d.appName+',')!==-1)lk=true;"
                "if(rv){rnk++;if(seenU||rv<lastR)ord=false;lastR=rv;}"
                "else{unr++;seenU=true;}"
                "}"
                "if(ord&&rnk>=2&&unr>=2)srcOk=1;"
                "var ms=sys._masterEntertainmentDataList.items||[],hf=0,hs=0;"
                "for(var j=0;j<ms.length;j++){"
                "var md=ms[j]&&ms[j].appData;"
                "if(md&&md.appName&&hid.indexOf(','+md.appName+',')!==-1){"
                "hf++;try{md.isVisible=true;}catch(e){}if(md.isVisible===false)hs++;"
                "}"
                "}"
                "if(!lk&&hf>=2&&hf===hs)hideOk=1;"
                "}"
                "var mm=fw&&fw._currTmpltInstance&&fw._currTmpltInstance.mainMenuControl;"
                "var loopOk=mm&&mm.constructor&&mm.constructor.prototype._ocMenuLoop===true?1:0;"
                "return 'cp='+cpOk+';boot='+boot+';spd='+spdOk+';src='+srcOk+"
                "';rnk='+rnk+';unr='+unr+';hide='+hideOk+';loop='+loopOk;",
            )
            assert (
                home_probe.get("cp") == "1"
                and home_probe.get("boot") == rec_f3[11]
                and home_probe.get("spd") == "1"
                and home_probe.get("src") == "1"
                and home_probe.get("hide") == "1"
                and home_probe.get("loop") == "1"
            ), f"Live Opera 12 HomeScreen runtime probe failed: {home_probe!r}"

            # Live async Opera 12 behavioral probe (runs right before --boot-recover reboot):
            # 1) Routes real CarPlay connect/menu/SBN MMUI messages -> asserts ocCarPlay dispatches
            #    SelectCarPlay, disconnect re-arms oc107:<boot>:A, and user input cancels edge.
            # 2) Verifies pressing Home (physical MMUI HomeScreen transition) during Mazda's
            #    'Connecting to CarPlay' loading alerts (system/SourceReconnect CarPlay and
            #    carplay/ConnectingDevice) skips CarPlay autoshow for that connection, then
            #    re-arms cleanly after disconnect (#379).
            # 3) Verifies system-hook.js no longer auto-clicks carplay/androidauto NoteOnUseData
            #    in Opera (#300 moved consent bypass to native carplay-dialog.so / aa.so).
            async_probe = _eval_opera_probe(
                cmu,
                "var fw=window.framework,cp=window.ocCarPlay;"
                "var tok=document.querySelector('meta[name=\"open-connect-token\"]');"
                "var boot=tok?tok.getAttribute('data-boot'):'';"
                "var origSend=fw.sendEventToMmui;"
                "var gotAuto=0,gotCpNote=0,gotAaNote=0,cpRearm=0,cpCancel=0;"
                "var cpHomeSr=0,cpHomeCd=0,cpRearmAfterSkip=0;"
                "var t0=Date.now(),timer=null,phase=0,phaseAt=0,baseAuto=0;"
                "var st0=String(fw._frameworkState||'none');"
                "var dEd=0,dMd=0,dRd=0,dHld=0;"
                "function isHomeIdle(){"
                "return fw._frameworkState===fw._FWK_STATE_IDLE&&"
                "fw.getCurrentApp()==='system'&&fw.getCurrCtxtId()==='HomeScreen';"
                "}"
                "function cleanup(){"
                "if(timer){clearInterval(timer);timer=null;}"
                "fw.sendEventToMmui=origSend;"
                "}"
                "function finish(){"
                "var st1=String(fw._frameworkState||'none');"
                "cleanup();"
                "done('cp_auto='+gotAuto+';cp_rearm='+cpRearm+';cp_cancel='+cpCancel+"
                "';cp_home_sr='+cpHomeSr+';cp_home_cd='+cpHomeCd+"
                "';cp_rearm_skip='+cpRearmAfterSkip+"
                "';cp_note='+gotCpNote+';aa_note='+gotAaNote+"
                "';st0='+st0+';st1='+st1+';ed='+dEd+';md='+dMd+';rd='+dRd+';hld='+dHld);"
                "}"
                "try{"
                "fw.sendEventToMmui=function(u,ev){"
                "if(u==='system'&&ev==='SelectCarPlay'){gotAuto++;return;}"
                "if(u==='carplay'&&ev==='SelectAgree'){gotCpNote=1;return;}"
                "if(u==='androidauto'&&ev==='SelectAndroidAuto'){gotAaNote=1;return;}"
                "return origSend.apply(this,arguments);"
                "};"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',msgId:'SendCPSessionState',"
                "params:{payload:{state:true,serialId:'oc-sim-1'}}});"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'system',msgId:'StatusMenuVisibleCarPlay',"
                "params:{payload:{appName:'carplay',state:'Visible'}}});"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',"
                "msgId:'TimedSbn_CarplayConnected',params:{payload:{}}});"
                "timer=setInterval(function(){"
                "try{"
                "var now=Date.now();"
                "if(phase===0&&(gotAuto||now-t0>10000)){"
                "var e0=cp.edge();"
                "dEd=e0&&e0.delivered?1:0;"
                "dMd=e0&&e0.menu&&e0.menu._cp&&e0.menu._cp.delivered?1:0;"
                "dRd=e0&&e0.ready&&e0.ready._cp&&e0.ready._cp.delivered?1:0;"
                "dHld=(cp.held?cp.held():cp.holding)?1:0;"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',msgId:'SendCPSessionState',"
                "params:{payload:{state:false}}});"
                "var mk='oc107:'+boot+':A';"
                "var wn=window.name||'';"
                "var ss='';try{ss=window.sessionStorage.getItem('oc107')||'';}catch(e){}"
                "if((wn===mk||ss===mk)&&!cp.edge())cpRearm=1;"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',msgId:'SendCPSessionState',"
                "params:{payload:{state:true,serialId:'oc-sim-2'}}});"
                "var hadEdge=!!cp.edge();"
                "cp.user('cw');"
                "if(hadEdge&&!cp.edge())cpCancel=1;"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',msgId:'SendCPSessionState',"
                "params:{payload:{state:false}}});"
                "baseAuto=gotAuto;"
                "fw.routeMmuiMsg({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',"
                "contextSeq:91,params:{payload:{audioSource:'CarPlay'}}});"
                "fw.routeMmuiMsg({msgType:'focusStack',appIdList:[{id:'system'}]});"
                "phase=1;phaseAt=now;"
                "}else if(phase===1&&((fw.getCurrentApp()==='system'&&fw.getCurrCtxtId()==='SourceReconnect'&&now-phaseAt>=120)||now-phaseAt>=2500)){"
                "fw.routeMmuiMsg({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:92});"
                "fw.routeMmuiMsg({msgType:'focusStack',appIdList:[{id:'system'}]});"
                "phase=2;phaseAt=now;"
                "}else if(phase===2&&((isHomeIdle()&&now-phaseAt>=120)||now-phaseAt>=3000)){"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',msgId:'SendCPSessionState',"
                "params:{payload:{state:true,serialId:'oc-sim-sr1'}}});"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'system',msgId:'StatusMenuCarPlayWifi',"
                "params:{payload:{appName:'carplay',appStatus:'Available'}}});"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',"
                "msgId:'TimedSbn_CarplayConnected',params:{payload:{}}});"
                "phase=3;phaseAt=now;"
                "}else if(phase===3&&((isHomeIdle()&&now-phaseAt>=500)||now-phaseAt>=3000)){"
                "cpHomeSr=(isHomeIdle()&&gotAuto===baseAuto)?1:0;"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',msgId:'SendCPSessionState',"
                "params:{payload:{state:false}}});"
                "baseAuto=gotAuto;"
                "fw.routeMmuiMsg({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'ConnectingDevice',contextSeq:93});"
                "fw.routeMmuiMsg({msgType:'focusStack',appIdList:[{id:'carplay'}]});"
                "phase=4;phaseAt=now;"
                "}else if(phase===4&&((fw.getCurrentApp()==='carplay'&&fw.getCurrCtxtId()==='ConnectingDevice'&&now-phaseAt>=120)||now-phaseAt>=3000)){"
                "fw.routeMmuiMsg({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:94});"
                "fw.routeMmuiMsg({msgType:'focusStack',appIdList:[{id:'system'}]});"
                "phase=5;phaseAt=now;"
                "}else if(phase===5&&((isHomeIdle()&&now-phaseAt>=120)||now-phaseAt>=3000)){"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',msgId:'SendCPSessionState',"
                "params:{payload:{state:true,serialId:'oc-sim-cd1'}}});"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'system',msgId:'StatusMenuVisibleCarPlay',"
                "params:{payload:{appName:'carplay',state:'Visible'}}});"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',"
                "msgId:'TimedSbn_CarplayConnected',params:{payload:{}}});"
                "phase=6;phaseAt=now;"
                "}else if(phase===6&&((isHomeIdle()&&now-phaseAt>=500)||now-phaseAt>=3000)){"
                "cpHomeCd=(isHomeIdle()&&gotAuto===baseAuto)?1:0;"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',msgId:'SendCPSessionState',"
                "params:{payload:{state:false}}});"
                "baseAuto=gotAuto;"
                "phase=7;phaseAt=now;"
                "}else if(phase===7&&((isHomeIdle()&&now-phaseAt>=120)||now-phaseAt>=3000)){"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',msgId:'SendCPSessionState',"
                "params:{payload:{state:true,serialId:'oc-sim-rearm2'}}});"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'system',msgId:'StatusMenuVisibleCarPlay',"
                "params:{payload:{appName:'carplay',state:'Visible'}}});"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',"
                "msgId:'TimedSbn_CarplayConnected',params:{payload:{}}});"
                "phase=8;phaseAt=now;"
                "}else if(phase===8&&(gotAuto>baseAuto||now-phaseAt>=3000)){"
                "cpRearmAfterSkip=(gotAuto>baseAuto)?1:0;"
                "fw.routeMmuiMsg({msgType:'msg',uiaId:'carplay',msgId:'SendCPSessionState',"
                "params:{payload:{state:false}}});"
                "finish();"
                "}"
                "}catch(e){cleanup();done('err=1');}"
                "},60);"
                "}catch(e){cleanup();done('err=1');}",
                timeout=40.0,
                async_mode=True,
            )
            assert (
                async_probe.get("cp_auto") == "2"
                and async_probe.get("cp_rearm") == "1"
                and async_probe.get("cp_cancel") == "1"
                and async_probe.get("cp_home_sr") == "1"
                and async_probe.get("cp_home_cd") == "1"
                and async_probe.get("cp_rearm_skip") == "1"
                and async_probe.get("cp_note") == "0"
                and async_probe.get("aa_note") == "0"
            ), f"Live Opera 12 ocCarPlay probe failed (#379): {async_probe!r}"

            # Verify warning.on flag and real Mazda v74 glibc 2.13 dynamic-linker resolution
            # (including -rpath) on every staged ARMv7 shared library.
            r_warn_flag = cmu.exec("test -f /tmp/open-connect/feature/warning.on")
            assert r_warn_flag.returncode == 0, "Expected warning.on flag staged in Phase F3"
            ld_checks = (
                (
                    "carplay-dialog.so",
                    "LD_PRELOAD= LD_LIBRARY_PATH=/jci/lib:/usr/lib:/lib "
                    "LD_TRACE_LOADED_OBJECTS=1 /lib/ld-linux.so.3 "
                    "/tmp/open-connect/feature/carplay-dialog.so",
                    (
                        "/tmp/open-connect/feature/blmjcicarplay.so",
                        "libjcidbus.so",
                        "libCarPlayClient.so",
                        "libdbus-1.so.3",
                    ),
                ),
                (
                    "aa.so",
                    "LD_PRELOAD= LD_LIBRARY_PATH=/jci/lib:/usr/lib:/lib "
                    "LD_TRACE_LOADED_OBJECTS=1 /lib/ld-linux.so.3 "
                    "/tmp/open-connect/feature/aa.so",
                    (
                        "blmjciaapa.so",
                        "libjcidbus.so",
                        "libaap_interface.so",
                        "libdevmgr_interface.so",
                    ),
                ),
                (
                    "aa-nms.so",
                    "LD_PRELOAD= LD_LIBRARY_PATH=/jci/lib:/usr/lib:/lib "
                    "LD_TRACE_LOADED_OBJECTS=1 /lib/ld-linux.so.3 "
                    "/tmp/open-connect/feature/aa-nms.so",
                    ("blm_nms.so",),
                ),
                (
                    "aa-tcp.so + aap_service",
                    "LD_LIBRARY_PATH=/jci/lib:/usr/lib:/lib "
                    "LD_PRELOAD=/tmp/open-connect/feature/aa-tcp.so "
                    "LD_TRACE_LOADED_OBJECTS=1 LD_WARN=1 LD_BIND_NOW=1 "
                    "/usr/bin/aap_service",
                    (
                        "/tmp/open-connect/feature/aa-tcp.so (0x",
                        "libdl.so.2",
                        "libc.so.6",
                    ),
                ),
                (
                    "carplay-touch.so + carplayd",
                    "LD_LIBRARY_PATH=/jci/lib:/usr/lib:/lib "
                    "LD_PRELOAD=/tmp/open-connect/feature/carplay-touch.so "
                    "LD_TRACE_LOADED_OBJECTS=1 LD_WARN=1 LD_BIND_NOW=1 "
                    "/usr/bin/carplayd",
                    (
                        "/tmp/open-connect/feature/carplay-touch.so (0x",
                        "libCoreUtils.so",
                        "libAirPlay.so",
                    ),
                ),
                (
                    "blmjcicarplay.so",
                    "LD_PRELOAD= LD_LIBRARY_PATH=/jci/lib:/usr/lib:/lib "
                    "LD_TRACE_LOADED_OBJECTS=1 /lib/ld-linux.so.3 "
                    "/tmp/open-connect/feature/blmjcicarplay.so",
                    ("libc.so.6",),
                ),
                (
                    "touch-disable.so",
                    "LD_PRELOAD= LD_LIBRARY_PATH=/jci/lib:/usr/lib:/lib "
                    "LD_TRACE_LOADED_OBJECTS=1 /lib/ld-linux.so.3 "
                    f"/tmp/mnt/data_persist/open-connect/packages/{rec_f3[3]}/touch-disable.so",
                    ("svc-com-jci-cpp-devices.so", "libdl.so.2"),
                ),
            )
            for label, cmd, expected_libs in ld_checks:
                r_ld = cmu.exec(cmd)
                assert (
                    r_ld.returncode == 0
                    and "not found" not in r_ld.output
                    and "ERROR:" not in r_ld.output
                    and "cannot be preloaded" not in r_ld.output
                    and "undefined symbol" not in r_ld.output
                ), f"Dynamic link check failed ({label}): {r_ld.output!r}"
                for lib in expected_libs:
                    assert lib in r_ld.output, (
                        f"Expected {lib!r} in ld-linux.so.3 output for {label}: {r_ld.output!r}"
                    )

            r_nv_f3 = cmu.exec("cat /sys/class/nvram/nv-config/keys/lvds_speed_restriction")
            assert r_nv_f3.returncode == 0 and r_nv_f3.output.strip() == "disable", (
                f"Expected NVRAM lvds_speed_restriction=disable, got: {r_nv_f3.output!r}"
            )
            dev_hashes = _hash_guest_files(cmu, STOCK_FILES)
            assert dev_hashes["/usr/bin/runlogin"] != stock_hashes["/usr/bin/runlogin"], (
                "Expected UART toggle to modify /usr/bin/runlogin"
            )
            assert dev_hashes["/etc/ssh/sshd_config"] != stock_hashes["/etc/ssh/sshd_config"], (
                "Expected SSH toggle to modify /etc/ssh/sshd_config"
            )
            assert dev_hashes["/config-mfg/passwd"] == stock_hashes["/config-mfg/passwd"], (
                "Expected SSH enablement not to alter /config-mfg/passwd"
            )

            # Simulate power-loss interrupted transaction (phase=set, before=cur, after=cur)
            interrupted_rev = rec_f3[2]
            interrupted_fields = list(rec_f3)
            interrupted_fields[1] = "set"
            interrupted_fields[6] = rec_f3[5]
            interrupted_fields[7] = rec_f3[5]
            interrupted_fields[8] = "-"
            interrupted_fields[9] = "3"
            interrupted_fields[10] = "-"
            interrupted_fields[11] = "-"
            interrupted_fields[12] = "-"
            interrupted_line = "|".join(interrupted_fields)
            r_inj = cmu.exec(
                f"printf '%s\\n' '{interrupted_line}' > /tmp/mnt/data_persist/open-connect/record && "
                "chmod 600 /tmp/mnt/data_persist/open-connect/record"
            )
            assert r_inj.returncode == 0, f"Failed to inject interrupted txn: {r_inj.output!r}"

            # Reboot -> startup-hook.sh must invoke install --boot-recover and recover cleanly!
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
            _wait_listener(cmu, timeout=25.0)
            rec_recov = _read_record_fields(cmu)
            assert (
                rec_recov[1] == "active"
                and rec_recov[6] == "-"
                and rec_recov[7] == "-"
                and rec_recov[9] == "2"
                and rec_recov[12] == "restart"
            ), (
                f"Expected --boot-recover to settle record back to active "
                f"(budget=2, restart): {rec_recov}"
            )
            assert rec_recov[2] != interrupted_rev, (
                f"Expected --boot-recover to commit a fresh revision: {rec_recov}"
            )
            assert cmu.exec("test -f /tmp/open-connect/selected").returncode == 0, (
                "Expected Open Connect active after --boot-recover"
            )
            phases["staged_features_and_boot_recover"] = "ok"
            print(
                "[phase F3] Verified staged feature matrix (nng-ready, touch-disable.so, "
                "aa-touch, aa-wireless, aa-nms, aa-tcp, wireless.sh, carplay.js, CarPlay Enhanced/HD, "
                "Audio sources, glibc 2.13 dynamic link, menuLoop, SSH/UART) & real "
                "--boot-recover recovery",
                flush=True,
            )

            # Phase F4: Manual Home -> Settings -> SystemTab -> Open Connect (live menuLoop=1!)
            #           -> In-UI Settings Uninstall (no USB!) -> exact stock rollback
            n_list2 = _count_log(cmu, "template transition complete for List2Tmplt")
            # From HomeScreen (focus index 2 = Communication), cw x2 -> Settings (index 4), select
            _step_keys(cmu, "cw", 2, delay=0.5)
            cmu.key("select")
            _wait_new_log(cmu, "template transition complete for List2Tmplt", n_list2, timeout=20.0)
            cmu.wait_for_screen_settle(quiet_sec=0.6, timeout=8.0)

            # Live Opera 12 List2Ctrl probe: verify holdScroll=1 (1000ms) & _ocListLoop=true
            list_probe = _eval_opera_probe(
                cmu,
                "var fw=window.framework;"
                "var c=fw&&fw._currTmpltInstance&&fw._currTmpltInstance.list2Ctrl;"
                "var hs=c&&c.properties&&c.properties.autoscrollTier1Timeout===1000?1:0;"
                "var ll=c&&c.constructor&&c.constructor.prototype&&"
                "c.constructor.prototype._ocListLoop===true?1:0;"
                "return 'hs='+hs+';ll='+ll;",
            )
            assert list_probe.get("hs") == "1" and list_probe.get("ll") == "1", (
                f"Live Opera 12 List2Ctrl probe failed: {list_probe!r}"
            )

            # SystemTab is always the rightmost Settings tab; TabsCtrl stops at the last tab,
            # so stepping right until no new List2Tmplt transition occurs lands on SystemTab.
            tabs_moved = 0
            for _ in range(8):
                n_tab = _count_log(cmu, "template transition complete for List2Tmplt")
                cmu.key("right")
                try:
                    _wait_new_log(
                        cmu, "template transition complete for List2Tmplt", n_tab, timeout=5.0
                    )
                except TimeoutError:
                    break
                tabs_moved += 1
                cmu.wait_for_screen_settle(quiet_sec=0.5, timeout=6.0)
            print(
                f"[phase F4] Reached rightmost Settings tab (SystemTab) after {tabs_moved} steps",
                flush=True,
            )
            cmu.wait_for_screen_settle(quiet_sec=0.8, timeout=8.0)

            # With menuLoop=1 active in Opera 12: ccw wraps row 0 -> About, ccw -> Open Connect!
            _step_keys(cmu, "ccw", 2, delay=0.3)
            _open_submenu(cmu, poll_frame)

            # Inside Open Connect Settings (row 0): ccw wraps -> row 11 About, ccw -> row 10 Uninstall!
            _step_keys(cmu, "ccw", 2, delay=0.3)
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            assert cmu.wait_for_reboot_request(timeout=90.0), (
                "In-UI Settings Uninstall did not request reboot"
            )

            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=True)
            _assert_clean_stock_post_uninstall(cmu, stock_hashes, stock_listings)
            phases["in_ui_settings_uninstall"] = "ok"
            print(
                "[phase F4] Verified live menuLoop=1 Settings navigation & in-UI Settings "
                "Uninstall (no USB) back to pristine stock SHA-256s & directory listings",
                flush=True,
            )
        except Exception:
            _dump_open_connect_diag(cmu)
            raise
    return phases


def _run_screenshots_suite(
    *,
    sim_harness_cls,
    state_dir: Path,
    usb_bundle: Path,
    artifacts_dir: Path,
    run_name: str,
    boot_timeout: float,
    save_screenshots: bool,
) -> dict[str, str]:
    """Capture a complete, fresh-default set of native 800x480 guide screenshots."""
    guide_dir = artifacts_dir / "guide"
    guide_dir.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, object]] = []
    phases: dict[str, str] = {}

    with (
        tempfile.TemporaryDirectory(prefix="oc-sim-shots-") as poll_td,
        sim_harness_cls.native(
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
            _cold_usb_install(cmu, usb_bundle, poll_frame, artifacts_dir, save_screenshots)
            cmu.eject_usb("sda1")
            cmu.reboot(ready_timeout=boot_timeout, keep_usb=False, auto_agree=False)
            _wait_completion_dialog(cmu, poll_frame, timeout=25.0)
            rec_init, init_cfg = _read_active_snapshot_file(cmu, "config")
            assert rec_init[1] == "active" and rec_init[12] == "installed", (
                f"Expected fresh 'installed' record for guide screenshots, got {rec_init!r}"
            )
            init_lines = set(init_cfg.splitlines())
            assert {
                "warning=1",
                "touch=1",
                "base=0",
                "wireless=0",
                "carplay-autoshow=0",
                "carplay-enhanced=1",
                "carplay-hd=0",
                "aa-density=0",
                "aa-touch=1",
                "aa-wireless=0",
                "source-order=0",
                "service.android-auto=1",
                "service.pandora=1",
                "service.siriusxm=1",
            }.issubset(init_lines), f"Unexpected fresh-install defaults: {init_cfg!r}"
            init_snap = rec_init[5]

            pkg_version_path = shlex.quote(
                f"/tmp/mnt/data_persist/open-connect/packages/{rec_init[3]}/VERSION"
            )
            r_meta = cmu.exec(
                "grep -E '^(JCI_SW_VER|JCI_SW_FLAVOR)=' /jci/version.ini && "
                f"v=$(cat {pkg_version_path}) && printf 'OC_VERSION=%s\\n' \"$v\""
            )
            assert r_meta.returncode == 0, f"Metadata probe failed: {r_meta.output!r}"
            meta_lines = dict(
                line.split("=", 1) for line in r_meta.output.splitlines() if "=" in line
            )
            for key in ("JCI_SW_VER", "JCI_SW_FLAVOR", "OC_VERSION"):
                assert meta_lines.get(key, "").strip(), (
                    f"Missing {key} in screenshot metadata: {r_meta.output!r}"
                )
            phases["fresh_default_boot"] = "ok"

            # Open Settings from the post-install completion dialog ("Open settings" = button2)
            n_list = _count_log(cmu, "template transition complete for List2Tmplt")
            _confirm_dialog_button2(cmu, poll_frame, trigger=False)
            _wait_new_log(cmu, "template transition complete for List2Tmplt", n_list, timeout=20.0)
            cmu.wait_for_screen_settle(quiet_sec=1.0, timeout=10.0)

            # Row 0: Touchscreen (top-level + 4-choice submenu)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-touchscreen.png",
                manifest,
                expect_slugs=(
                    "open_connect",
                    "touchscreen",
                    "always_enabled",
                    "apple_carplay",
                    "android_auto",
                ),
            )
            _open_submenu(cmu, poll_frame)
            _snap_guide_png(
                cmu,
                guide_dir,
                "touchscreen-choices.png",
                manifest,
                expect_slugs=(
                    "touchscreen",
                    "factory_behavior",
                    "always_enabled",
                    "always_disabled",
                    "menus_nav",
                ),
            )
            _leave_submenu(cmu, poll_frame)

            # Row 1: Startup disclaimer
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-startup-disclaimer.png",
                manifest,
                expect_slugs=("open_connect", "startup_disclaimer", "skip"),
            )

            # Row 2: Startup optimizations
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-startup-optimizations.png",
                manifest,
                expect_slugs=("open_connect", "startup_optimizations"),
            )

            # Row 3: Apple CarPlay submenu (6 rows)
            _step_row(cmu, "cw", poll_frame, 1)
            _open_submenu(cmu, poll_frame)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-wireless-carplay.png",
                manifest,
                expect_slugs=("apple_carplay", "wireless_carplay", "usb_phone_projection"),
            )
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-prefer-wireless.png",
                manifest,
                expect_slugs=("apple_carplay", "usb_phone_projection"),
            )
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-show-carplay-on-connection.png",
                manifest,
                expect_slugs=("apple_carplay", "show_carplay_on_connection"),
            )
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-enhanced-carplay.png",
                manifest,
                expect_slugs=("apple_carplay", "enhanced_carplay"),
            )
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-high-resolution-carplay.png",
                manifest,
                expect_slugs=("apple_carplay", "high_resolution_carplay"),
            )
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-hud-navigation.png",
                manifest,
                expect_slugs=("apple_carplay", "hud_navigation"),
            )
            _leave_submenu(cmu, poll_frame)

            # Row 4: Android Auto submenu
            _step_row(cmu, "cw", poll_frame, 1)
            _open_submenu(cmu, poll_frame)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-android-auto.png",
                manifest,
                expect_slugs=(
                    "android_auto",
                    "wireless_android_auto",
                    "usb_phone_projection",
                    "touchscreen",
                    "display_density",
                ),
            )
            _leave_submenu(cmu, poll_frame)

            # Row 5: Audio sources submenu (Source order + choices + Pandora + SiriusXM)
            _step_row(cmu, "cw", poll_frame, 1)
            _open_submenu(cmu, poll_frame)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-source-order.png",
                manifest,
                expect_slugs=("audio_sources", "source_order", "pandora", "siriusxm"),
            )
            _open_submenu(cmu, poll_frame)
            _snap_guide_png(
                cmu,
                guide_dir,
                "source-order-choices.png",
                manifest,
                expect_slugs=("source_order", "factory_order", "phone_media_first"),
            )
            _leave_submenu(cmu, poll_frame)
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-pandora.png",
                manifest,
                expect_slugs=("audio_sources", "pandora"),
            )
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-siriusxm.png",
                manifest,
                expect_slugs=("audio_sources", "siriusxm"),
            )
            _leave_submenu(cmu, poll_frame)

            # Row 6: Commander Dial submenu
            _step_row(cmu, "cw", poll_frame, 1)
            _open_submenu(cmu, poll_frame)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-commander-dial.png",
                manifest,
                expect_slugs=("commander_dial", "wrap_around_menus_lists", "faster_hold_scroll"),
            )
            _leave_submenu(cmu, poll_frame)

            # Row 7: Backup & restore submenu
            _step_row(cmu, "cw", poll_frame, 1)
            _open_submenu(cmu, poll_frame)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-backup-restore.png",
                manifest,
                expect_slugs=("backup_restore", "export_preferences", "import_preferences"),
            )
            _leave_submenu(cmu, poll_frame)

            # Row 8: Developer options submenu
            _step_row(cmu, "cw", poll_frame, 1)
            _open_submenu(cmu, poll_frame)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-developer-options.png",
                manifest,
                expect_slugs=(
                    "developer_options",
                    "uart",
                    "ssh",
                    "import_public_key",
                    "export_diagnostic_log",
                ),
            )
            _leave_submenu(cmu, poll_frame)

            # Row 10: Uninstall (Commander Dial skips disabled row 9 Apply changes)
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-uninstall.png",
                manifest,
                expect_slugs=("open_connect", "apply_changes", "uninstall", "about"),
            )
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-apply-changes-disabled.png",
                manifest,
                expect_slugs=("open_connect", "apply_changes", "uninstall", "about"),
            )

            # Row 11: About
            _step_row(cmu, "cw", poll_frame, 1)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-about.png",
                manifest,
                expect_slugs=("open_connect", "apply_changes", "uninstall", "about"),
            )

            # Toggle Wrap-around menus & lists to enable Apply changes (row 9) and its dialog
            # Row 11 (About) -> 10 (Uninstall) -> 8 (Developer options, skipping disabled 9) ->
            # 7 (Backup & restore) -> 6 (Commander Dial)
            _step_row(cmu, "ccw", poll_frame, 4)
            _open_submenu(cmu, poll_frame)
            probe_dial = _probe_visible_page_text(
                cmu, ("commander_dial", "wrap_around_menus_lists")
            )
            assert probe_dial.get("ok") == "1", (
                f"Expected Commander Dial submenu before enabling Apply changes: {probe_dial!r}"
            )
            _confirm_dialog_button2(cmu, poll_frame, trigger=True)
            _wait_snapshot_config(
                cmu,
                ("menu-loop=1",),
                prev_snap=init_snap,
                require_restart=True,
                timeout=20.0,
            )
            cmu.wait_for_screen_settle(quiet_sec=0.5, timeout=5.0)
            _leave_submenu(cmu, poll_frame)

            # Row 6 (Commander Dial) -> 7 (Backup & restore) -> 8 (Developer options) ->
            # 9 (Apply changes, now enabled)
            _step_row(cmu, "cw", poll_frame, 3)
            _snap_guide_png(
                cmu,
                guide_dir,
                "setting-apply-changes-enabled.png",
                manifest,
                expect_slugs=("open_connect", "apply_changes", "uninstall", "about"),
            )

            h_dlg = _body_hash(cmu, poll_frame)
            cmu.key("select")
            _wait_for_body_change(cmu, h_dlg, poll_frame, timeout=10.0)
            _snap_guide_png(
                cmu,
                guide_dir,
                "apply-changes-confirm.png",
                manifest,
                expect_slugs=("apply_changes", "restart_mazda_connect"),
                expect_dialog=True,
            )

            manifest_payload = {
                "firmware_version": meta_lines.get("JCI_SW_VER", ""),
                "firmware_flavor": meta_lines.get("JCI_SW_FLAVOR", ""),
                "open_connect_version": meta_lines.get("OC_VERSION", ""),
                "usb_bundle": usb_bundle.name,
                "count": len(manifest),
                "screenshots": manifest,
            }
            (guide_dir / "manifest.json").write_text(
                json.dumps(manifest_payload, indent=2) + "\n",
                encoding="utf-8",
            )
            phases["guide_screenshots_captured"] = f"{len(manifest)} pngs"
            print(
                f"[screenshots] Captured {len(manifest)} guide screenshots -> {guide_dir}",
                flush=True,
            )
        except Exception:
            _dump_open_connect_diag(cmu)
            raise
    return phases


def run_suite(
    *,
    sim_dir: Path,
    state_dir: Path,
    usb_bundle: Path,
    artifacts_dir: Path,
    run_name: str,
    suite: str,
    boot_timeout: float,
    save_screenshots: bool,
) -> dict[str, object]:
    if str(sim_dir) not in sys.path:
        sys.path.insert(0, str(sim_dir))

    from cmu_sim.harness import SimHarness

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    t_start = time.monotonic()
    summary: dict[str, object] = {
        "suite": suite,
        "usb_bundle": usb_bundle.name,
        "phases": {},
    }
    phases: dict[str, str] = {}

    if suite in ("lifecycle", "all"):
        phases.update(
            _run_lifecycle_suite(
                sim_harness_cls=SimHarness,
                state_dir=state_dir,
                usb_bundle=usb_bundle,
                artifacts_dir=artifacts_dir,
                run_name=f"{run_name}-lifecycle" if suite == "all" else run_name,
                boot_timeout=boot_timeout,
                save_screenshots=save_screenshots,
            )
        )
    if suite in ("features", "all"):
        phases.update(
            _run_features_suite(
                sim_harness_cls=SimHarness,
                state_dir=state_dir,
                usb_bundle=usb_bundle,
                artifacts_dir=artifacts_dir,
                run_name=f"{run_name}-features" if suite == "all" else run_name,
                boot_timeout=boot_timeout,
                save_screenshots=save_screenshots,
            )
        )
    if suite == "screenshots":
        phases.update(
            _run_screenshots_suite(
                sim_harness_cls=SimHarness,
                state_dir=state_dir,
                usb_bundle=usb_bundle,
                artifacts_dir=artifacts_dir,
                run_name=run_name,
                boot_timeout=boot_timeout,
                save_screenshots=save_screenshots,
            )
        )

    summary["phases"] = phases
    summary["elapsed_sec"] = round(time.monotonic() - t_start, 2)
    (artifacts_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(
        f"=== ALL CMU SIMULATOR E2E PHASES ({suite}) PASSED in {summary['elapsed_sec']}s ===",
        flush=True,
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Open Connect real-CMU simulator E2E suite.")
    parser.add_argument(
        "--suite",
        choices=("lifecycle", "features", "all", "screenshots"),
        default="all",
        help=(
            "E2E suite shard to run (default: all; 'all' runs lifecycle + features "
            "and excludes screenshots)."
        ),
    )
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
        suite=args.suite,
        boot_timeout=args.boot_timeout,
        save_screenshots=args.save_screenshots,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
