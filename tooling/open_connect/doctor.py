"""Unified read-only pre-flight health check across all Mazda CMU bench hardware.

Checks 12 V B+ power (FNIRSI DPS-150), 12 V ACC relay (LCUS-1), CMU UART
(FT232R), CMU Ethernet SSH, webcam/mic (AVFoundation), and attached test phones
(Android adb + iOS libimobiledevice) in a single structured JSON report.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from open_connect.capture import CaptureError, list_avfoundation_devices
from open_connect.ops import (
    REMOTE_ENV,
    discover_relay_port,
    parse_boot_id,
    parse_uptime,
    run_ssh,
    utc_now,
    validate_host,
)
from open_connect.phones import probe_android_phones, probe_ios_phones
from open_connect.power import (
    Dps150Client,
    LockError,
    PowerError,
    ResourceLock,
    discover_dps150_port,
)
from open_connect.session import IDENTITY

DEFAULT_SSH_HOST = "cmu-bench"
DEFAULT_SSH_CONFIG_REL = Path(".bench-state/replacement-ssh.conf")


def _probe_uart_port() -> dict[str, Any]:
    try:
        from serial.tools import list_ports  # type: ignore[import-untyped]

        vid, pid, expected_serial = IDENTITY
        matches = [
            {"device": p.device, "serial": p.serial_number, "description": p.description}
            for p in list_ports.comports()
            if p.vid == vid and p.pid == pid
        ]
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    exact = [m for m in matches if m["serial"] == expected_serial]
    if exact:
        return {"ok": True, "port": exact[0]["device"], "serial": expected_serial}
    if matches:
        return {
            "ok": False,
            "error": f"FT232R present but serial != {expected_serial}",
            "found": matches,
        }
    return {"ok": False, "error": f"No FT232R UART ({vid:04x}:{pid:04x}) detected"}


def _probe_acc_relay() -> dict[str, Any]:
    env_port = os.environ.get("OC_ACC_RELAY_PORT")
    if env_port:
        if os.path.exists(env_port):
            return {"ok": True, "port": env_port, "source": "OC_ACC_RELAY_PORT"}
        return {"ok": False, "error": f"OC_ACC_RELAY_PORT does not exist: {env_port}"}
    try:
        port = discover_relay_port()
        return {"ok": True, "port": port}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _probe_dps150() -> dict[str, Any]:
    try:
        port = discover_dps150_port()
        owner = os.environ.get("HC_TERMINAL_ID") or f"oc-{os.getpid()}"
        with ResourceLock("dps150", owner=owner, purpose="bench doctor"):
            with Dps150Client(port) as psu:
                st = psu.read_status()
        prot_ok = st.get("protection") == "NONE"
        res: dict[str, Any] = {"ok": prot_ok, "port": port, **st}
        if not prot_ok:
            res["error"] = f"DPS-150 protection tripped: {st.get('protection')}"
        return res
    except (PowerError, LockError, ImportError, OSError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _probe_cmu_ssh(host: str, ssh_config: Path | None) -> dict[str, Any]:
    try:
        validate_host(host)
    except ValueError as exc:
        return {"ok": False, "host": host, "error": str(exc)}
    if ssh_config is not None and not ssh_config.is_file():
        return {"ok": False, "host": host, "error": f"SSH config not found: {ssh_config}"}
    cmd = (
        f"{REMOTE_ENV}"
        "cat /proc/uptime; echo '---'; cat /proc/sys/kernel/random/boot_id; echo '---'; "
        'awk \'$1=="/dev/ffx01p1"&&$2=="/"{print $3,$4}\' /proc/mounts'
    )
    try:
        rc, out, err = run_ssh(host, ssh_config, cmd, timeout=5.0)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "host": host, "error": f"{type(exc).__name__}: {exc}"}
    if rc != 0:
        return {"ok": False, "host": host, "rc": rc, "error": err.strip() or out.strip()}
    parts = [p.strip() for p in out.split("---")]
    uptime_s = parse_uptime(parts[0]) if len(parts) > 0 else None
    boot_id = parse_boot_id(parts[1]) if len(parts) > 1 else None
    mount_line = parts[2] if len(parts) > 2 else ""
    rootfs_ro = mount_line == "relfs ro,noatime"
    return {
        "ok": rootfs_ro and uptime_s is not None and boot_id is not None,
        "host": host,
        "uptime_s": uptime_s,
        "boot_id": boot_id,
        "rootfs_mount": mount_line,
        "rootfs_ro_verified": rootfs_ro,
    }


def _probe_camera() -> dict[str, Any]:
    try:
        devs = list_avfoundation_devices()
        usb_video = [d for d in devs["video"] if "capture screen" not in d["name"].lower()]
        return {
            "ok": bool(usb_video),
            "video_devices": devs["video"],
            "audio_devices": devs["audio"],
        }
    except (CaptureError, OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def run_doctor(*, host: str = DEFAULT_SSH_HOST, ssh_config: Path | None = None) -> dict[str, Any]:
    """Run all read-only bench hardware checks and summarize readiness."""
    checks: dict[str, Any] = {
        "power_dps150": _probe_dps150(),
        "acc_relay": _probe_acc_relay(),
        "uart": _probe_uart_port(),
        "cmu_ssh": _probe_cmu_ssh(host, ssh_config),
        "camera": _probe_camera(),
        "phones": {
            "android": probe_android_phones(),
            "ios": probe_ios_phones(),
        },
    }
    android_ready = any(
        d.get("state") == "device" for d in checks["phones"]["android"].get("devices", [])
    )
    ios_ready = bool(checks["phones"]["ios"].get("devices"))
    checks["phones"]["ok"] = android_ready or ios_ready

    degraded = [name for name, info in checks.items() if not info.get("ok")]
    return {
        "outcome": "ok" if not degraded else "degraded",
        "timestamp": utc_now(),
        "degraded_subsystems": degraded,
        "checks": checks,
    }


def doctor_main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``oc bench doctor``."""
    parser = argparse.ArgumentParser(
        prog="oc bench doctor",
        description=(
            "Run a read-only pre-flight health check across all connected bench hardware "
            "(DPS-150 B+ power, LCUS-1 ACC relay, FT232R UART, CMU SSH, webcam/mic, and test phones). "
            "Dry-run by default; pass --live to probe hardware."
        ),
    )
    parser.add_argument("--live", action="store_true", help="probe connected bench hardware")
    parser.add_argument(
        "--host", default=DEFAULT_SSH_HOST, help=f"CMU SSH alias (default: {DEFAULT_SSH_HOST})"
    )
    parser.add_argument(
        "--ssh-config",
        type=Path,
        default=None,
        help="SSH config path (defaults to .bench-state/replacement-ssh.conf if present)",
    )
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))

    try:
        validate_host(args.host)
    except ValueError as exc:
        parser.error(str(exc))

    ssh_cfg = args.ssh_config
    if ssh_cfg is None:
        candidate = Path.cwd() / DEFAULT_SSH_CONFIG_REL
        if candidate.is_file():
            ssh_cfg = candidate

    if not args.live:
        print(
            json.dumps(
                {
                    "outcome": "dry_run_not_executed",
                    "live": False,
                    "host": args.host,
                    "ssh_config": str(ssh_cfg) if ssh_cfg else None,
                    "subsystems": [
                        "power_dps150",
                        "acc_relay",
                        "uart",
                        "cmu_ssh",
                        "camera",
                        "phones",
                    ],
                },
                indent=2,
            )
        )
        return 0

    report = run_doctor(host=args.host, ssh_config=ssh_cfg)
    print(json.dumps(report, indent=2))
    return 0 if report["outcome"] == "ok" else 1
