"""Host-side CLI driver for the Open Connect Bench USB 2.0 Matrix & Isolated 12V ACC board.

Communicates with the plug-in Arduino Nano 3.0 (CH340, 115200 8N1, newline-delimited
JSON protocol) defined in hardware/bench-usb-mux/ (Rev 2.0 dual-host CMU/Mac mini +
3x downstream USB devices + isolated 12V ACC). Dry-run by default; pass --live to
open the serial port and mutate bench hardware state.

Coexistence note: both this board's Arduino Nano (CH340) and legacy LCUS-1 USB relays
use VID:PID 1A86:7523. Set OC_BENCH_MUX_PORT (and OC_ACC_RELAY_PORT if a legacy LCUS-1
is also attached) to bypass auto-probing.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from typing import Any

MUX_BAUD = 115200
CH340_VID = 0x1A86
CH340_PID = 0x7523
EXPECTED_FW_PREFIX = "bench-usb-mux-"

USB_TARGET_MAP = {
    "off": ("USB OFF", "off"),
    "unplug": ("USB UNPLUG", "off"),
    "0": ("USB 0", "dev0"),
    "dev0": ("USB 0", "dev0"),
    "1": ("USB 1", "dev1"),
    "dev1": ("USB 1", "dev1"),
    "2": ("USB 2", "dev2"),
    "dev2": ("USB 2", "dev2"),
}

USB_HOSTS = ("cmu", "mini")


class MuxError(RuntimeError):
    """Raised when the Bench USB Matrix controller fails or returns a protocol error."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_json_reply(raw_line: bytes) -> dict[str, Any]:
    try:
        text = raw_line.decode("ascii", errors="strict").strip()
    except UnicodeDecodeError as exc:
        raise MuxError(f"non-ASCII serial noise from bench USB mux: {raw_line!r}") from exc
    if not text:
        raise MuxError("empty reply from bench USB mux controller")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise MuxError(f"malformed JSON reply from bench USB mux: {text!r}") from exc
    if not isinstance(data, dict):
        raise MuxError(f"expected JSON object reply, got {type(data).__name__}")
    return data


def _open_serial(port: str, timeout: float = 1.5) -> Any:
    import serial  # local import so dry-run works without pyserial

    return serial.Serial(
        port,
        MUX_BAUD,
        timeout=timeout,
        write_timeout=timeout,
        dsrdtr=False,
        rtscts=False,
        exclusive=True,
    )


def _write_line(ser: Any, line: str) -> None:
    payload = (line.strip() + "\n").encode("ascii")
    written = ser.write(payload)
    if written != len(payload):
        raise MuxError(f"short serial write ({written}/{len(payload)} bytes)")
    if hasattr(ser, "flush"):
        ser.flush()


def send_mux_command(
    port: str,
    command: str,
    *,
    timeout: float = 1.5,
    wait_usb_idle: bool = False,
    expected_usb: str | None = None,
    expected_host: str | None = None,
    wait_timeout: float = 3.0,
    serial_factory: Any = None,
) -> dict[str, Any]:
    """Send a single ASCII command line to the Nano controller and return parsed JSON reply."""
    opener = serial_factory or _open_serial
    with opener(port, timeout=timeout) as ser:
        if hasattr(ser, "reset_input_buffer"):
            ser.reset_input_buffer()
        _write_line(ser, command)
        reply = _parse_json_reply(ser.readline())
        if not reply.get("ok"):
            raise MuxError(f"controller rejected {command!r}: {reply.get('error', reply)}")

        if wait_usb_idle:
            deadline = time.monotonic() + wait_timeout
            while reply.get("usb_busy"):
                if time.monotonic() >= deadline:
                    raise MuxError("timed out waiting for USB break-before-make transition")
                time.sleep(0.05)
                _write_line(ser, "STATUS")
                reply = _parse_json_reply(ser.readline())
                if not reply.get("ok"):
                    raise MuxError(f"controller STATUS error: {reply.get('error', reply)}")
            if expected_usb is not None and reply.get("usb") != expected_usb:
                raise MuxError(
                    f"USB channel converged to {reply.get('usb')!r} instead of expected "
                    f"{expected_usb!r} (interrupted by manual button or concurrent command)"
                )
            if expected_host is not None and reply.get("host") != expected_host:
                raise MuxError(
                    f"USB host converged to {reply.get('host')!r} instead of expected "
                    f"{expected_host!r} (interrupted by manual button or concurrent command)"
                )
        return reply


def discover_mux_port(
    *,
    ports_provider: Any = None,
    serial_factory: Any = None,
) -> str:
    """Locate the Bench USB Matrix Nano by probing CH340 ports with PING.

    Safely ignores unrelated CH340 devices (e.g. legacy LCUS-1 ACC relay) because only
    the bench-usb-mux firmware replies with {"ok":true,"pong":true,"fw":"bench-usb-mux-*"}.
    """
    if ports_provider is None:
        from serial.tools import list_ports

        ports = list(list_ports.comports())
    else:
        ports = list(ports_provider())

    candidates = [p.device for p in ports if p.vid == CH340_VID and p.pid == CH340_PID]
    if not candidates:
        raise MuxError(
            "no CH340 (1A86:7523) serial device found; pass --port or set OC_BENCH_MUX_PORT"
        )

    matched: list[str] = []
    for dev in candidates:
        try:
            reply = send_mux_command(dev, "PING", timeout=1.0, serial_factory=serial_factory)
            fw = str(reply.get("fw", ""))
            if reply.get("pong") is True and fw.startswith(EXPECTED_FW_PREFIX):
                matched.append(dev)
        except Exception:
            continue

    if len(matched) == 1:
        return matched[0]
    if not matched:
        raise MuxError(
            f"probed {len(candidates)} CH340 port(s) ({', '.join(candidates)}) but none responded "
            "as bench-usb-mux firmware; check J7 (RUN/FLASH) jumper and pass --port explicitly"
        )
    raise MuxError(
        f"multiple bench-usb-mux controllers found ({', '.join(matched)}); pass --port explicitly"
    )


def _build_command(args: argparse.Namespace) -> tuple[str, bool, str | None, str | None]:
    """Return (wire_command, wait_usb_idle, expected_usb, expected_host) for parsed CLI args."""
    if args.subcmd == "status":
        return ("STATUS", False, None, None)
    if args.subcmd == "ping":
        return ("PING", False, None, None)
    if args.subcmd == "reset":
        return ("RESET", False, None, None)
    if args.subcmd == "host":
        host = str(args.target)
        return (f"HOST {host.upper()}", bool(args.wait), None, host)
    if args.subcmd == "usb":
        wire, expected = USB_TARGET_MAP[args.channel]
        host = getattr(args, "host", None)
        if host:
            wire = f"{wire} {host.upper()}"
        return (wire, bool(args.wait), expected, host)
    if args.subcmd == "kac":
        return (f"KAC {args.state.upper()}", False, None, None)
    if args.subcmd == "acc":
        if args.state == "cycle":
            secs = int(round(args.off_seconds))
            return (f"ACC CYCLE {secs}", False, None, None)
        return (f"ACC {args.state.upper()}", False, None, None)
    raise ValueError(f"unsupported subcommand: {args.subcmd}")


def mux_main(
    argv: list[str] | None = None,
    *,
    ports_provider: Any = None,
    serial_factory: Any = None,
) -> int:
    # Shared parent allows --port and --live either BEFORE or AFTER the subcommand!
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--port",
        default=argparse.SUPPRESS,
        help="serial device path (defaults to OC_BENCH_MUX_PORT or auto-probe via PING)",
    )
    common.add_argument(
        "--live",
        action="store_true",
        default=argparse.SUPPRESS,
        help="open serial port and execute command",
    )

    parser = argparse.ArgumentParser(
        prog="oc bench mux",
        description="Control the Open Connect Bench USB 2.0 Matrix & Isolated 12V ACC controller.",
        parents=[common],
    )

    sub = parser.add_subparsers(dest="subcmd", required=True)
    sub.add_parser(
        "status", parents=[common], help="read current USB host, channel, KAC, and ACC state"
    )
    sub.add_parser(
        "ping", parents=[common], help="verify controller responsiveness and firmware version"
    )
    sub.add_parser(
        "reset",
        parents=[common],
        help="reset controller to fail-safe defaults (HOST CMU, USB OFF, KAC ON, ACC OFF)",
    )

    p_host = sub.add_parser(
        "host",
        parents=[common],
        help="select active upstream USB host (cmu = Mazda CMU Port 1, mini = Mac mini wired USB)",
    )
    p_host.add_argument("target", choices=USB_HOSTS)
    p_host.add_argument(
        "--wait",
        action="store_true",
        help="wait until break-before-make 0.0V bleed and dry relay settle completes",
    )

    p_usb = sub.add_parser(
        "usb",
        parents=[common],
        help="select downstream USB device (break-before-make with 0.0V bleed)",
    )
    p_usb.add_argument("channel", choices=tuple(USB_TARGET_MAP))
    p_usb.add_argument(
        "--host",
        choices=USB_HOSTS,
        default=None,
        help="optionally switch upstream host (cmu or mini) atomically with the device switch",
    )
    p_usb.add_argument(
        "--wait",
        action="store_true",
        help="wait until break-before-make 0.0V bleed and settle sequence completes",
    )

    p_kac = sub.add_parser(
        "kac",
        parents=[common],
        help="enable or disable Keep-Alive Charge (5V) for idle devices",
    )
    p_kac.add_argument("state", choices=("on", "off"))

    p_acc = sub.add_parser(
        "acc",
        parents=[common],
        help="control the galvanically isolated 12V ACC ignition relay",
    )
    p_acc.add_argument("state", choices=("on", "off", "cycle"))
    p_acc.add_argument(
        "--off-seconds",
        type=float,
        default=40.0,
        help="seconds to hold ACC OFF during cycle (default: 40; >=15 required for cold CMU boot)",
    )
    p_acc.add_argument(
        "--allow-short",
        action="store_true",
        help="allow --off-seconds < 15 (may trigger QuickStart resume instead of cold boot)",
    )

    args = parser.parse_args(argv)
    live = bool(getattr(args, "live", False))
    port = getattr(args, "port", None) or os.environ.get("OC_BENCH_MUX_PORT") or None

    if args.subcmd == "acc" and args.state == "cycle":
        if not 1 <= args.off_seconds <= 300:
            parser.error("--off-seconds must be between 1 and 300 seconds")
        if args.off_seconds < 15.0 and not args.allow_short:
            parser.error(
                "--off-seconds < 15 may not allow full CMU shutdown; use >= 15 or pass --allow-short"
            )

    wire_cmd, wait_idle, expected_usb, expected_host = _build_command(args)

    if not live:
        print(
            json.dumps(
                {
                    "outcome": "dry_run_not_executed",
                    "command": wire_cmd,
                    "wait_usb_idle": wait_idle,
                    "port": port or "auto (CH340 PING probe)",
                    "opens_port": False,
                }
            )
        )
        return 0

    try:
        port = port or discover_mux_port(
            ports_provider=ports_provider, serial_factory=serial_factory
        )
        reply = send_mux_command(
            port,
            wire_cmd,
            wait_usb_idle=wait_idle,
            expected_usb=expected_usb,
            expected_host=expected_host,
            serial_factory=serial_factory,
        )
    except (Exception, KeyboardInterrupt) as exc:
        print(
            json.dumps(
                {
                    "outcome": "failed",
                    "command": wire_cmd,
                    "port": port,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
        )
        return 1

    print(
        json.dumps(
            {
                "outcome": "ok",
                "command": wire_cmd,
                "port": port,
                "controller": reply,
                "timestamp_utc": _utc_now(),
            }
        )
    )
    return 0
