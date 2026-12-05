"""Host instrumentation for attached Android (adb) and iOS (libimobiledevice) bench phones.

Provides structured status inspection and synchronized log capture
(``adb logcat`` + ``idevicesyslog``) to pair alongside ``oc bench watch``.
All operations default to a dry run unless ``--live`` is supplied.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from open_connect.ops import _terminate_and_reap, utc_now
from open_connect.power import _install_sigterm_as_keyboard_interrupt

_ANDROID_SERIAL_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_IOS_UDID_RE = re.compile(r"^[A-Fa-f0-9-]{8,64}$")


class PhoneError(RuntimeError):
    """Raised when phone tooling or log capture fails."""


def _find_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", "/usr/local/bin"):
        candidate = os.path.join(prefix, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _count_file_lines(path: Path) -> int:
    """Count newline bytes in bounded chunks (never loads whole log into RAM)."""
    count = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            count += chunk.count(b"\n")
    return count


def parse_adb_devices(output: str) -> list[dict[str, Any]]:
    """Parse ``adb devices -l`` output into structured device dicts."""
    devices: list[dict[str, Any]] = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        meta: dict[str, str] = {}
        for tok in parts[2:]:
            if ":" in tok:
                k, v = tok.split(":", 1)
                meta[k] = v
        devices.append(
            {
                "serial": serial,
                "state": state,
                "model": meta.get("model"),
                "device": meta.get("device"),
                "product": meta.get("product"),
                "transport": "tcpip" if ":" in serial else "usb",
            }
        )
    return devices


def parse_android_battery(dumpsys_text: str) -> dict[str, Any]:
    """Extract battery percentage and power flags from ``dumpsys battery``."""
    info: dict[str, Any] = {}
    m_lvl = re.search(r"^\s*level:\s*(\d+)", dumpsys_text, re.M)
    if m_lvl:
        info["battery_pct"] = int(m_lvl.group(1))
    powered = []
    for kind in ("AC", "USB", "Wireless"):
        if re.search(rf"^\s*{kind} powered:\s*true", dumpsys_text, re.M | re.I):
            powered.append(kind.lower())
    info["powered_by"] = powered
    return info


def parse_android_power_state(dumpsys_text: str) -> dict[str, Any]:
    """Extract screen wakefulness from ``dumpsys power``."""
    m = re.search(r"mWakefulness=(\w+)", dumpsys_text)
    if not m:
        return {}
    wake = m.group(1)
    return {"wakefulness": wake, "screen_awake": wake.lower() == "awake"}


def probe_android_phones(*, runner=subprocess.run) -> dict[str, Any]:
    """Inspect all connected Android devices via adb (strictly read-only)."""
    adb = _find_tool("adb")
    if not adb:
        return {"available": False, "error": "adb not found", "devices": []}
    try:
        res = runner(
            [adb, "devices", "-l"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=6.0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "error": f"{type(exc).__name__}: {exc}", "devices": []}
    if res.returncode != 0:
        return {"available": False, "error": (res.stderr or res.stdout).strip(), "devices": []}
    devices = parse_adb_devices(res.stdout or "")
    for dev in devices:
        if dev["state"] != "device":
            continue
        ser = dev["serial"]
        try:
            ver = runner(
                [adb, "-s", ser, "shell", "getprop ro.build.version.release"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=4.0,
            )
            if ver.returncode == 0 and ver.stdout.strip():
                dev["android_version"] = ver.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            bat = runner(
                [adb, "-s", ser, "shell", "dumpsys battery"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=4.0,
            )
            if bat.returncode == 0:
                dev.update(parse_android_battery(bat.stdout or ""))
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            pwr = runner(
                [adb, "-s", ser, "shell", "dumpsys power | grep -m1 mWakefulness="],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=4.0,
            )
            if pwr.returncode == 0:
                dev.update(parse_android_power_state(pwr.stdout or ""))
        except (OSError, subprocess.TimeoutExpired):
            pass
    return {"available": True, "adb": adb, "devices": devices}


def probe_ios_phones(*, runner=subprocess.run) -> dict[str, Any]:
    """Inspect all connected iOS devices via libimobiledevice (strictly read-only)."""
    idevice_id = _find_tool("idevice_id")
    ideviceinfo = _find_tool("ideviceinfo")
    if not idevice_id:
        return {"available": False, "error": "idevice_id not found", "devices": []}
    try:
        res = runner(
            [idevice_id, "-l"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=6.0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "error": f"{type(exc).__name__}: {exc}", "devices": []}
    if res.returncode != 0:
        return {"available": False, "error": (res.stderr or res.stdout).strip(), "devices": []}
    udids = [line.strip() for line in (res.stdout or "").splitlines() if line.strip()]
    devices: list[dict[str, Any]] = []
    for udid in udids:
        entry: dict[str, Any] = {"udid": udid}
        if ideviceinfo:
            for key, field in (
                ("DeviceName", "name"),
                ("ProductType", "product_type"),
                ("ProductVersion", "ios_version"),
                ("WiFiAddress", "wifi_mac"),
            ):
                try:
                    r = runner(
                        [ideviceinfo, "-u", udid, "-k", key],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=4.0,
                    )
                    if r.returncode == 0 and r.stdout.strip():
                        entry[field] = r.stdout.strip()
                except (OSError, subprocess.TimeoutExpired):
                    pass
            try:
                r = runner(
                    [
                        ideviceinfo,
                        "-u",
                        udid,
                        "-q",
                        "com.apple.mobile.battery",
                        "-k",
                        "BatteryCurrentCapacity",
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=4.0,
                )
                if r.returncode == 0 and r.stdout.strip().isdigit():
                    entry["battery_pct"] = int(r.stdout.strip())
            except (OSError, subprocess.TimeoutExpired):
                pass
        devices.append(entry)
    return {
        "available": True,
        "idevice_id": idevice_id,
        "idevicesyslog": _find_tool("idevicesyslog"),
        "devices": devices,
    }


def _reap_all_children(procs: list[tuple[str, subprocess.Popen[bytes] | None, Any, Path]]) -> None:
    """Guarantee every spawned child is terminated/reaped and every FD closed even on interrupts."""
    for _name, proc, fh, _path in procs:
        if proc is not None:
            try:
                _terminate_and_reap(proc, grace=2.0)
            except BaseException:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except BaseException:
                    pass
        if fh is not None:
            try:
                fh.close()
            except BaseException:
                pass


def capture_phone_logs(
    bundle_dir: Path,
    *,
    duration_s: float = 10.0,
    android_serial: str | None = None,
    ios_udid: str | None = None,
    popen_factory=subprocess.Popen,
) -> dict[str, Any]:
    """Capture synchronized Android logcat and iOS syslog into ``bundle_dir``."""
    if android_serial is not None and not _ANDROID_SERIAL_RE.fullmatch(android_serial):
        raise PhoneError(f"Invalid --android-serial {android_serial!r}")
    if ios_udid is not None and not _IOS_UDID_RE.fullmatch(ios_udid):
        raise PhoneError(f"Invalid --ios-udid {ios_udid!r}")

    # Phase 1: Resolve all target devices BEFORE spawning any background logger.
    plans: list[tuple[str, list[str], Path]] = []
    skipped: dict[str, str] = {}

    adb = _find_tool("adb")
    if adb:
        if android_serial:
            ser: str | None = android_serial
        else:
            android = probe_android_phones()
            ready = [d["serial"] for d in android["devices"] if d.get("state") == "device"]
            ser = ready[0] if ready else None
        if ser:
            plans.append(
                (
                    "android",
                    [adb, "-s", ser, "logcat", "-v", "threadtime", "-T", "1"],
                    bundle_dir / "android-logcat.log",
                )
            )
        else:
            skipped["android"] = "no authorized adb device connected"
    else:
        skipped["android"] = "adb not installed"

    idevicesyslog = _find_tool("idevicesyslog")
    if idevicesyslog:
        if ios_udid:
            udid: str | None = ios_udid
        else:
            ios = probe_ios_phones()
            udids = [d["udid"] for d in ios["devices"]]
            udid = udids[0] if udids else None
        if udid:
            plans.append(("ios", [idevicesyslog, "-u", udid], bundle_dir / "ios-syslog.log"))
        else:
            skipped["ios"] = "no iOS device connected"
    else:
        skipped["ios"] = "idevicesyslog not installed"

    if not plans:
        raise PhoneError(f"No captureable phones found ({skipped})")

    bundle_dir.mkdir(parents=True, exist_ok=True)
    started = utc_now()
    procs: list[tuple[str, subprocess.Popen[bytes] | None, Any, Path]] = []

    # Phase 2: Spawn all loggers inside one try/finally so partial failures never leak children/FDs.
    try:
        for name, cmd, out_path in plans:
            fh = out_path.open("wb")
            try:
                proc = popen_factory(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=fh,
                    stderr=subprocess.STDOUT,
                )
            except BaseException:
                fh.close()
                raise
            procs.append((name, proc, fh, out_path))
        time.sleep(duration_s)
    finally:
        _reap_all_children(procs)

    captured: dict[str, Any] = {}
    for name, _proc, _fh, path in procs:
        captured[name] = {
            "path": str(path),
            "bytes": path.stat().st_size,
            "lines": _count_file_lines(path),
        }
    manifest = {
        "started_at": started,
        "finished_at": utc_now(),
        "duration_s": duration_s,
        "captured": captured,
        "skipped": skipped,
    }
    (bundle_dir / "phone-logs-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return {"bundle": str(bundle_dir), **manifest}


def phones_main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``oc bench phones``."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--live",
        action="store_true",
        default=argparse.SUPPRESS,
        help="query attached phones",
    )

    parser = argparse.ArgumentParser(
        prog="oc bench phones",
        description=(
            "Inspect attached Android (adb) and iOS (libimobiledevice) bench phones "
            "or capture synchronized phone logs. Dry-run by default; pass --live to run."
        ),
        parents=[common],
    )
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser(
        "status", parents=[common], help="report connected Android and iOS bench phone status"
    )

    p_logs = sub.add_parser(
        "logs",
        parents=[common],
        help="capture synchronized adb logcat + idevicesyslog into a bundle dir",
    )
    p_logs.add_argument(
        "--bundle", type=Path, required=True, help="directory for phone log outputs"
    )
    p_logs.add_argument(
        "--duration", type=float, default=10.0, help="capture duration in seconds (default: 10.0)"
    )
    p_logs.add_argument("--android-serial", default=None, help="explicit adb serial")
    p_logs.add_argument("--ios-udid", default=None, help="explicit iOS UDID")

    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    live = bool(getattr(args, "live", False))

    if args.action == "logs":
        if not (0.5 <= args.duration <= 600.0):
            parser.error("--duration must be between 0.5 and 600.0 seconds")
        if args.android_serial is not None and not _ANDROID_SERIAL_RE.fullmatch(
            args.android_serial
        ):
            parser.error(f"invalid --android-serial {args.android_serial!r}")
        if args.ios_udid is not None and not _IOS_UDID_RE.fullmatch(args.ios_udid):
            parser.error(f"invalid --ios-udid {args.ios_udid!r}")

    if not live:
        preview: dict[str, Any] = {
            "outcome": "dry_run_not_executed",
            "live": False,
            "action": args.action,
        }
        if args.action == "logs":
            preview["bundle"] = str(args.bundle)
            preview["duration_s"] = args.duration
        print(json.dumps(preview, indent=2))
        return 0

    prev_sigterm = _install_sigterm_as_keyboard_interrupt()
    try:
        if args.action == "status":
            result = {
                "outcome": "ok",
                "timestamp": utc_now(),
                "android": probe_android_phones(),
                "ios": probe_ios_phones(),
            }
            print(json.dumps(result, indent=2))
            return 0
        if args.action == "logs":
            res = capture_phone_logs(
                args.bundle,
                duration_s=args.duration,
                android_serial=args.android_serial,
                ios_udid=args.ios_udid,
            )
            print(json.dumps({"outcome": "ok", **res}, indent=2))
            return 0
    except (PhoneError, OSError, subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
        print(json.dumps({"outcome": "error", "error": f"{type(exc).__name__}: {exc}"}, indent=2))
        return 1
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
    return 1
