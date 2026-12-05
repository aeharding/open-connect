"""FNIRSI DPS-150 12 V B+ programmable power supply telemetry & safe output control.

Read-only voltage/current policy: this module intentionally NEVER writes voltage
or current setpoints (vset/iset/OVP/OCP) so an agent cannot accidentally raise
the verified 12 V CMU rail. Only telemetry readback (0xA1/0xFF, 0xC3) and
output-enable switching (0xB1/0xDB) are implemented.

All operations default to a dry run unless ``--live`` is supplied.
"""

from __future__ import annotations

import argparse
import csv
import fcntl
import json
import os
import stat
import struct
import sys
import time
from pathlib import Path
from typing import Any

from open_connect.ops import utc_now

DPS150_VID = 0x2E3C
DPS150_PID = 0x5740
DPS150_BAUD = 115200
DPS150_SLEEP_CURRENT_A = 0.15

HEADER_TX = 0xF1
HEADER_RX = 0xF0
CMD_GET = 0xA1
CMD_SET = 0xB1
CMD_CONNECT = 0xC1

REG_VIN = 0xC0
REG_LIVE = 0xC3
REG_TEMP = 0xC4
REG_OUTPUT_ENABLE = 0xDB
REG_ALL = 0xFF

PROTECTION_NAMES = {
    0: "NONE",
    1: "OVP",
    2: "OCP",
    3: "OPP",
    4: "OTP",
    5: "LVP",
    6: "REP",
}


class PowerError(RuntimeError):
    """Raised when DPS-150 discovery, framing, or verification fails."""


class ResourceLock:
    """Persistent private flock helper for serialized bench peripherals (DPS-150, camera)."""

    def __init__(self, name: str, *, owner: str = "oc", purpose: str = "live") -> None:
        self.directory = Path("/tmp") / f"cmu-bench-locks-{os.getuid()}"
        self.path = self.directory / f"peripheral-{name}.lock"
        self.owner = owner
        self.purpose = purpose
        self.fd: int | None = None

    def __enter__(self) -> ResourceLock:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
            raise PowerError("lock directory must be owned, private, and not a symlink")
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            finfo = os.fstat(fd)
            if (
                not stat.S_ISREG(finfo.st_mode)
                or finfo.st_uid != os.getuid()
                or finfo.st_nlink != 1
            ):
                raise PowerError("unsafe lock inode")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.fd = fd
            meta = {
                "pid": os.getpid(),
                "owner": self.owner,
                "purpose": self.purpose,
                "acquired_at": utc_now(),
            }
            os.ftruncate(fd, 0)
            os.write(fd, (json.dumps(meta) + "\n").encode("utf-8"))
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            self.fd = None
            raise
        return self

    def __exit__(self, *_: object) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def build_packet(cmd: int, reg: int, data: bytes = b"") -> bytes:
    """Build a checksummed FNIRSI DPS-150 outgoing frame."""
    if len(data) > 255:
        raise ValueError("DPS-150 payload length must fit in uint8")
    chk = (reg + len(data) + sum(data)) & 0xFF
    return bytes([HEADER_TX, cmd & 0xFF, reg & 0xFF, len(data)]) + data + bytes([chk])


def parse_packets(buf: bytes) -> list[tuple[int, int, bytes]]:
    """Extract all valid checksummed 0xF0 packets from a raw byte buffer."""
    packets: list[tuple[int, int, bytes]] = []
    i = 0
    n = len(buf)
    while i + 5 <= n:
        if buf[i] != HEADER_RX:
            i += 1
            continue
        cmd = buf[i + 1]
        reg = buf[i + 2]
        length = buf[i + 3]
        end = i + 4 + length + 1
        if end > n:
            break
        payload = buf[i + 4 : i + 4 + length]
        chk = buf[i + 4 + length]
        calc = (reg + length + sum(payload)) & 0xFF
        if chk == calc:
            packets.append((cmd, reg, payload))
            i = end
        else:
            i += 1
    return packets


def parse_full_dump(payload: bytes) -> dict[str, Any]:
    """Decode the 139-byte (or >=111-byte) FNIRSI DPS-150 GET ALL (0xFF) frame."""
    if len(payload) < 111:
        raise PowerError(f"DPS-150 0xFF dump too short ({len(payload)} bytes < 111)")
    vin = struct.unpack_from("<f", payload, 0)[0]
    vset = struct.unpack_from("<f", payload, 4)[0]
    iset = struct.unpack_from("<f", payload, 8)[0]
    vout = struct.unpack_from("<f", payload, 12)[0]
    iout = struct.unpack_from("<f", payload, 16)[0]
    pout = struct.unpack_from("<f", payload, 20)[0]
    temp_c = struct.unpack_from("<f", payload, 24)[0]
    ovp = struct.unpack_from("<f", payload, 76)[0]
    ocp = struct.unpack_from("<f", payload, 80)[0]
    opp = struct.unpack_from("<f", payload, 84)[0]
    otp = struct.unpack_from("<f", payload, 88)[0]
    lvp = struct.unpack_from("<f", payload, 92)[0]
    ah = struct.unpack_from("<f", payload, 99)[0]
    wh = struct.unpack_from("<f", payload, 103)[0]
    output_on = bool(payload[107])
    prot_code = int(payload[108])
    cc_cv_code = int(payload[109])

    if not output_on:
        cmu_state = "off"
    elif iout < DPS150_SLEEP_CURRENT_A:
        cmu_state = "sleep"
    else:
        cmu_state = "active"

    return {
        "output_on": output_on,
        "cmu_power_state": cmu_state,
        "vout_v": round(vout, 3),
        "iout_a": round(iout, 3),
        "pout_w": round(pout, 3),
        "vset_v": round(vset, 3),
        "iset_a": round(iset, 3),
        "vin_v": round(vin, 3),
        "temp_c": round(temp_c, 2),
        "mode": "CV" if cc_cv_code == 1 else "CC",
        "protection": PROTECTION_NAMES.get(prot_code, f"UNKNOWN({prot_code})"),
        "ah": round(ah, 4),
        "wh": round(wh, 4),
        "limits": {
            "ovp_v": round(ovp, 2),
            "ocp_a": round(ocp, 2),
            "opp_w": round(opp, 2),
            "otp_c": round(otp, 1),
            "lvp_v": round(lvp, 2),
        },
    }


def discover_dps150_port(explicit_port: str | None = None) -> str:
    """Locate the FNIRSI DPS-150 USB CDC port (VID:PID 2E3C:5740)."""
    if explicit_port:
        return explicit_port
    env_port = os.environ.get("OC_DPS150_PORT")
    if env_port:
        return env_port
    from serial.tools import list_ports  # type: ignore[import-untyped]

    matches = [
        p.device for p in list_ports.comports() if p.vid == DPS150_VID and p.pid == DPS150_PID
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise PowerError(
            "No FNIRSI DPS-150 found (VID:PID 2E3C:5740). "
            "Check USB connection or pass --port / OC_DPS150_PORT."
        )
    raise PowerError(
        f"Multiple FNIRSI DPS-150 devices found ({matches}); pass --port or OC_DPS150_PORT."
    )


def _open_dps150_serial(port: str):
    import serial  # type: ignore[import-untyped]

    return serial.Serial(port, DPS150_BAUD, timeout=0.25, rtscts=True)


class Dps150Client:
    """Safe context-managed client for FNIRSI DPS-150 telemetry and output toggle."""

    def __init__(self, port: str, *, serial_factory=_open_dps150_serial) -> None:
        self.port = port
        self._serial_factory = serial_factory
        self._ser: Any = None

    def __enter__(self) -> Dps150Client:
        self._ser = self._serial_factory(self.port)
        self._ser.reset_input_buffer()
        self._ser.write(build_packet(CMD_CONNECT, 0x00, b"\x01"))
        self._ser.flush()
        time.sleep(0.12)
        return self

    def __exit__(self, *_: object) -> None:
        if self._ser is not None:
            try:
                self._ser.write(build_packet(CMD_CONNECT, 0x00, b"\x00"))
                self._ser.flush()
                time.sleep(0.05)
            except Exception:
                pass
            try:
                self._ser.close()
            finally:
                self._ser = None

    def read_status(self, *, attempts: int = 3) -> dict[str, Any]:
        """Request and parse a full 0xFF status snapshot (never mutates setpoints)."""
        assert self._ser is not None
        for _ in range(attempts):
            self._ser.reset_input_buffer()
            self._ser.write(build_packet(CMD_GET, REG_ALL, b"\x00"))
            self._ser.flush()
            deadline = time.monotonic() + 0.8
            buf = bytearray()
            while time.monotonic() < deadline:
                chunk = self._ser.read(512)
                if chunk:
                    buf.extend(chunk)
                    for _cmd, reg, payload in parse_packets(bytes(buf)):
                        if reg == REG_ALL and len(payload) >= 111:
                            status = parse_full_dump(payload)
                            # Apply any fresher 0xC3 live measurement in the same burst
                            for _c2, r2, p2 in parse_packets(bytes(buf)):
                                if r2 == REG_LIVE and len(p2) == 12:
                                    v, a, w = struct.unpack("<fff", p2)
                                    status["vout_v"] = round(v, 3)
                                    status["iout_a"] = round(a, 3)
                                    status["pout_w"] = round(w, 3)
                                    status["cmu_power_state"] = (
                                        "off"
                                        if not status["output_on"]
                                        else ("sleep" if a < DPS150_SLEEP_CURRENT_A else "active")
                                    )
                            return status
                else:
                    time.sleep(0.03)
        raise PowerError(f"Timed out waiting for DPS-150 0xFF telemetry on {self.port}")

    def set_output(self, on: bool) -> dict[str, Any]:
        """Toggle DC output enable (register 0xDB) and verify via readback."""
        assert self._ser is not None
        self._ser.write(build_packet(CMD_SET, REG_OUTPUT_ENABLE, b"\x01" if on else b"\x00"))
        self._ser.flush()
        time.sleep(0.15)
        status = self.read_status()
        if status["output_on"] != on:
            raise PowerError(
                f"DPS-150 output state did not converge to {'ON' if on else 'OFF'} "
                f"(observed output_on={status['output_on']})"
            )
        return status


def _hoist_global_flags(argv: list[str]) -> list[str]:
    """Allow --live and --port either before or after the subcommand."""
    hoisted: list[str] = []
    rest: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--live":
            hoisted.append(tok)
            i += 1
        elif tok == "--port" and i + 1 < len(argv):
            hoisted.extend([tok, argv[i + 1]])
            i += 2
        elif tok.startswith("--port="):
            hoisted.append(tok)
            i += 1
        else:
            rest.append(tok)
            i += 1
    return hoisted + rest


def power_main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``oc bench power``."""
    parser = argparse.ArgumentParser(
        prog="oc bench power",
        description=(
            "Read telemetry or toggle DC output on the FNIRSI DPS-150 12 V B+ supply. "
            "Dry-run by default; pass --live to open the serial port. "
            "Voltage/current setpoints are strictly read-only."
        ),
    )
    parser.add_argument("--live", action="store_true", help="open DPS-150 serial port")
    parser.add_argument(
        "--port", default=None, help="explicit serial device (overrides 2E3C:5740 auto-discovery)"
    )
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("status", help="read live voltage, current, power, temp, and limits")
    sub.add_parser("on", help="enable DPS-150 DC output (keeps existing voltage setpoint)")
    sub.add_parser("off", help="disable DPS-150 DC output (hard 12 V B+ cut)")

    p_cyc = sub.add_parser("cycle", help="hard power-cycle 12 V B+ (off -> wait -> on)")
    p_cyc.add_argument(
        "--off-seconds",
        type=float,
        default=5.0,
        help="seconds to hold B+ OFF before re-enabling (default: 5.0)",
    )

    p_samp = sub.add_parser("sample", help="sample live V/A/W telemetry over time")
    p_samp.add_argument(
        "--duration", type=float, default=10.0, help="sampling duration in seconds (default: 10.0)"
    )
    p_samp.add_argument(
        "--interval", type=float, default=0.5, help="seconds between samples (default: 0.5)"
    )
    p_samp.add_argument("--output", type=Path, default=None, help="optional CSV path for samples")

    args = parser.parse_args(_hoist_global_flags(list(sys.argv[1:] if argv is None else argv)))

    if args.action == "cycle" and not (0.5 <= args.off_seconds <= 120.0):
        parser.error("--off-seconds must be between 0.5 and 120.0")
    if args.action == "sample":
        if not (0.5 <= args.duration <= 3600.0):
            parser.error("--duration must be between 0.5 and 3600.0")
        if not (0.1 <= args.interval <= 60.0):
            parser.error("--interval must be between 0.1 and 60.0")

    if not args.live:
        preview: dict[str, Any] = {
            "outcome": "dry_run_not_executed",
            "live": False,
            "action": args.action,
            "port": args.port or os.environ.get("OC_DPS150_PORT") or "auto(2E3C:5740)",
            "modifies_output": args.action in ("on", "off", "cycle"),
            "modifies_setpoints": False,
        }
        if args.action == "cycle":
            preview["off_seconds"] = args.off_seconds
        elif args.action == "sample":
            preview["duration_s"] = args.duration
            preview["interval_s"] = args.interval
            preview["output"] = str(args.output) if args.output else None
        print(json.dumps(preview, indent=2))
        return 0

    try:
        port = discover_dps150_port(args.port)
        owner = os.environ.get("HC_TERMINAL_ID") or f"oc-{os.getpid()}"
        with ResourceLock("dps150", owner=owner, purpose=f"power {args.action}"):
            with Dps150Client(port) as psu:
                if args.action == "status":
                    st = psu.read_status()
                    print(
                        json.dumps(
                            {"outcome": "ok", "timestamp": utc_now(), "port": port, "power": st},
                            indent=2,
                        )
                    )
                    return 0
                if args.action == "on":
                    st = psu.set_output(True)
                    print(
                        json.dumps(
                            {"outcome": "ok", "timestamp": utc_now(), "port": port, "power": st},
                            indent=2,
                        )
                    )
                    return 0
                if args.action == "off":
                    st = psu.set_output(False)
                    print(
                        json.dumps(
                            {"outcome": "ok", "timestamp": utc_now(), "port": port, "power": st},
                            indent=2,
                        )
                    )
                    return 0
                if args.action == "cycle":
                    before = psu.read_status()
                    off_st = psu.set_output(False)
                    time.sleep(args.off_seconds)
                    on_st = psu.set_output(True)
                    print(
                        json.dumps(
                            {
                                "outcome": "ok",
                                "timestamp": utc_now(),
                                "port": port,
                                "off_seconds": args.off_seconds,
                                "before": before,
                                "during_off": off_st,
                                "after": on_st,
                            },
                            indent=2,
                        )
                    )
                    return 0
                if args.action == "sample":
                    samples: list[dict[str, Any]] = []
                    t0 = time.monotonic()
                    deadline = t0 + args.duration
                    while True:
                        st = psu.read_status()
                        samples.append(
                            {
                                "timestamp": utc_now(),
                                "elapsed_s": round(time.monotonic() - t0, 3),
                                "output_on": st["output_on"],
                                "cmu_power_state": st["cmu_power_state"],
                                "vout_v": st["vout_v"],
                                "iout_a": st["iout_a"],
                                "pout_w": st["pout_w"],
                                "temp_c": st["temp_c"],
                                "mode": st["mode"],
                            }
                        )
                        now = time.monotonic()
                        if now >= deadline:
                            break
                        time.sleep(min(args.interval, max(0.0, deadline - now)))
                    if args.output:
                        args.output.parent.mkdir(parents=True, exist_ok=True)
                        with args.output.open("w", newline="", encoding="utf-8") as fh:
                            w = csv.DictWriter(fh, fieldnames=list(samples[0].keys()))
                            w.writeheader()
                            w.writerows(samples)
                    currents = [s["iout_a"] for s in samples]
                    watts = [s["pout_w"] for s in samples]
                    print(
                        json.dumps(
                            {
                                "outcome": "ok",
                                "port": port,
                                "sample_count": len(samples),
                                "output": str(args.output) if args.output else None,
                                "iout_min_a": min(currents),
                                "iout_max_a": max(currents),
                                "iout_avg_a": round(sum(currents) / len(currents), 3),
                                "pout_avg_w": round(sum(watts) / len(watts), 3),
                                "last": samples[-1],
                            },
                            indent=2,
                        )
                    )
                    return 0
    except (PowerError, OSError) as exc:
        print(json.dumps({"outcome": "error", "error": str(exc)}, indent=2))
        return 1
    return 1
