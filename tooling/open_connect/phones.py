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
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from open_connect.ops import _terminate_and_reap, utc_now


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
    res = runner([adb, "devices", "-l"], capture_output=True, text=True, timeout=6.0)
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
                capture_output=True,
                text=True,
                timeout=4.0,
            )
            if ver.returncode == 0 and ver.stdout.strip():
                dev["android_version"] = ver.stdout.strip()
        except Exception:
            pass
        try:
            bat = runner(
                [adb, "-s", ser, "shell", "dumpsys battery"],
                capture_output=True,
                text=True,
                timeout=4.0,
            )
            if bat.returncode == 0:
                dev.update(parse_android_battery(bat.stdout or ""))
        except Exception:
            pass
        try:
            pwr = runner(
                [adb, "-s", ser, "shell", "dumpsys power | grep -m1 mWakefulness="],
                capture_output=True,
                text=True,
                timeout=4.0,
            )
            if pwr.returncode == 0:
                dev.update(parse_android_power_state(pwr.stdout or ""))
        except Exception:
            pass
    return {"available": True, "adb": adb, "devices": devices}


def probe_ios_phones(*, runner=subprocess.run) -> dict[str, Any]:
    """Inspect all connected iOS devices via libimobiledevice (strictly read-only)."""
    idevice_id = _find_tool("idevice_id")
    ideviceinfo = _find_tool("ideviceinfo")
    if not idevice_id:
        return {"available": False, "error": "idevice_id not found", "devices": []}
    res = runner([idevice_id, "-l"], capture_output=True, text=True, timeout=6.0)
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
                        capture_output=True,
                        text=True,
                        timeout=4.0,
                    )
                    if r.returncode == 0 and r.stdout.strip():
                        entry[field] = r.stdout.strip()
                except Exception:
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
                    capture_output=True,
                    text=True,
                    timeout=4.0,
                )
                if r.returncode == 0 and r.stdout.strip().isdigit():
                    entry["battery_pct"] = int(r.stdout.strip())
            except Exception:
                pass
        devices.append(entry)
    return {
        "available": True,
        "idevice_id": idevice_id,
        "idevicesyslog": _find_tool("idevicesyslog"),
        "devices": devices,
    }


def capture_phone_logs(
    bundle_dir: Path,
    *,
    duration_s: float = 10.0,
    android_serial: str | None = None,
    ios_udid: str | None = None,
) -> dict[str, Any]:
    """Capture synchronized Android logcat and iOS syslog into ``bundle_dir``."""
    bundle_dir.mkdir(parents=True, exist_ok=True)
    procs: list[tuple[str, subprocess.Popen[bytes], Any, Path]] = []
    skipped: dict[str, str] = {}

    adb = _find_tool("adb")
    if adb:
        android = probe_android_phones()
        ready = [d["serial"] for d in android["devices"] if d.get("state") == "device"]
        ser = android_serial or (ready[0] if ready else None)
        if ser:
            out_path = bundle_dir / "android-logcat.log"
            fh = out_path.open("wb")
            proc = subprocess.Popen(
                [adb, "-s", ser, "logcat", "-v", "threadtime", "-T", "1"],
                stdout=fh,
                stderr=subprocess.STDOUT,
            )
            procs.append(("android", proc, fh, out_path))
        else:
            skipped["android"] = "no authorized adb device connected"
    else:
        skipped["android"] = "adb not installed"

    idevicesyslog = _find_tool("idevicesyslog")
    if idevicesyslog:
        ios = probe_ios_phones()
        udids = [d["udid"] for d in ios["devices"]]
        udid = ios_udid or (udids[0] if udids else None)
        if udid:
            out_path = bundle_dir / "ios-syslog.log"
            fh = out_path.open("wb")
            proc = subprocess.Popen(
                [idevicesyslog, "-u", udid],
                stdout=fh,
                stderr=subprocess.STDOUT,
            )
            procs.append(("ios", proc, fh, out_path))
        else:
            skipped["ios"] = "no iOS device connected"
    else:
        skipped["ios"] = "idevicesyslog not installed"

    if not procs:
        return {"bundle": str(bundle_dir), "captured": {}, "skipped": skipped}

    started = utc_now()
    try:
        time.sleep(duration_s)
    finally:
        for _name, proc, fh, _path in procs:
            _terminate_and_reap(proc, grace=2.0)
            fh.close()

    captured: dict[str, Any] = {}
    for name, _proc, _fh, path in procs:
        data = path.read_bytes()
        captured[name] = {
            "path": str(path),
            "bytes": len(data),
            "lines": data.count(b"\n"),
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


def _hoist_live(argv: list[str]) -> list[str]:
    hoisted = [tok for tok in argv if tok == "--live"]
    rest = [tok for tok in argv if tok != "--live"]
    return hoisted + rest


def phones_main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``oc bench phones``."""
    parser = argparse.ArgumentParser(
        prog="oc bench phones",
        description=(
            "Inspect attached Android (adb) and iOS (libimobiledevice) bench phones "
            "or capture synchronized phone logs. Dry-run by default; pass --live to run."
        ),
    )
    parser.add_argument("--live", action="store_true", help="query attached phones")
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("status", help="report connected Android and iOS bench phone status")

    p_logs = sub.add_parser(
        "logs", help="capture synchronized adb logcat + idevicesyslog into a bundle dir"
    )
    p_logs.add_argument(
        "--bundle", type=Path, required=True, help="directory for phone log outputs"
    )
    p_logs.add_argument(
        "--duration", type=float, default=10.0, help="capture duration in seconds (default: 10.0)"
    )
    p_logs.add_argument("--android-serial", default=None, help="explicit adb serial")
    p_logs.add_argument("--ios-udid", default=None, help="explicit iOS UDID")

    args = parser.parse_args(_hoist_live(list(sys.argv[1:] if argv is None else argv)))

    if args.action == "logs" and not (0.5 <= args.duration <= 600.0):
        parser.error("--duration must be between 0.5 and 600.0 seconds")

    if not args.live:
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
    except (PhoneError, OSError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"outcome": "error", "error": str(exc)}, indent=2))
        return 1
    return 1
