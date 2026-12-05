"""FNIRSI DPS-150 12 V B+ programmable power supply telemetry & safe output control.

Read-only voltage/current policy: ``build_packet()`` structurally forbids any
``CMD_SET`` write except ``REG_OUTPUT_ENABLE`` (``0xDB`` with ``0x00``/``0x01``)
so an agent cannot accidentally alter the verified 12 V CMU rail setpoints.

All operations default to a dry run unless ``--live`` is supplied.
"""

from __future__ import annotations

import argparse
import csv
import fcntl
import json
import math
import os
import re
import signal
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

_LOCK_NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")


class LockError(RuntimeError):
    """Raised when a peripheral ResourceLock cannot be safely acquired."""


class PowerError(RuntimeError):
    """Raised when DPS-150 discovery, framing, or verification fails."""


def _install_sigterm_as_keyboard_interrupt():
    """Convert SIGTERM to KeyboardInterrupt so finally blocks always execute."""
    prev = signal.getsignal(signal.SIGTERM)

    def _handle(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt("terminated by SIGTERM")

    signal.signal(signal.SIGTERM, _handle)
    return prev


class ResourceLock:
    """Persistent private flock helper for serialized bench peripherals (DPS-150, camera)."""

    def __init__(
        self,
        name: str,
        *,
        owner: str = "oc",
        purpose: str = "live",
        directory: Path | None = None,
    ) -> None:
        if not isinstance(name, str) or not _LOCK_NAME_RE.fullmatch(name):
            raise LockError(f"invalid resource lock name {name!r}")
        self.name = name
        self.directory = directory or (Path("/tmp") / f"cmu-bench-locks-{os.getuid()}")
        self.path = self.directory / f"peripheral-{name}.lock"
        self.owner = owner
        self.purpose = purpose
        self.fd: int | None = None

    def __enter__(self) -> ResourceLock:
        if self.fd is not None:
            raise LockError(f"ResourceLock({self.name!r}) is already held")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
            raise LockError("lock directory must be owned, private, and not a symlink")
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            finfo = os.fstat(fd)
            if (
                not stat.S_ISREG(finfo.st_mode)
                or finfo.st_uid != os.getuid()
                or finfo.st_nlink != 1
                or (finfo.st_mode & 0o077)
            ):
                raise LockError("unsafe lock inode (permissions, owner, or hardlink check failed)")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                holder = ""
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    raw = os.read(fd, 512).decode("utf-8", "replace").strip()
                    if raw:
                        holder = f" (holder: {raw})"
                except OSError:
                    pass
                raise LockError(f"bench peripheral lock '{self.name}' is busy{holder}") from exc
            self.fd = fd
            meta = {
                "pid": os.getpid(),
                "owner": self.owner,
                "purpose": self.purpose,
                "acquired_at": utc_now(),
            }
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, (json.dumps(meta) + "\n").encode("utf-8"))
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            self.fd = None
            raise
        return self

    def __exit__(self, *_: object) -> None:
        if self.fd is not None:
            fd = self.fd
            self.fd = None
            os.close(fd)


def build_packet(cmd: int, reg: int, data: bytes = b"") -> bytes:
    """Build a checksummed FNIRSI DPS-150 outgoing frame.

    Enforces the read-only setpoint invariant structurally: any ``CMD_SET`` frame
    other than ``REG_OUTPUT_ENABLE`` (``0xDB``) with payload ``0x00`` or ``0x01``
    is rejected with ``PowerError``.
    """
    cmd_b = cmd & 0xFF
    reg_b = reg & 0xFF
    if len(data) > 255:
        raise ValueError("DPS-150 payload length must fit in uint8")
    if cmd_b == CMD_SET and not (reg_b == REG_OUTPUT_ENABLE and data in (b"\x00", b"\x01")):
        raise PowerError(
            f"Refusing DPS-150 write to register 0x{reg_b:02X}: "
            "only output enable (0xDB = 0x00/0x01) is permitted"
        )
    chk = (reg_b + len(data) + sum(data)) & 0xFF
    return bytes([HEADER_TX, cmd_b, reg_b, len(data)]) + data + bytes([chk])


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
            # Advance past stray 0xF0 noise rather than stalling remaining buffer bytes.
            i += 1
            continue
        payload = buf[i + 4 : i + 4 + length]
        chk = buf[i + 4 + length]
        calc = (reg + length + sum(payload)) & 0xFF
        if chk == calc:
            packets.append((cmd, reg, payload))
            i = end
        else:
            i += 1
    return packets


def _require_finite(val: float, name: str) -> float:
    if not math.isfinite(val):
        raise PowerError(f"DPS-150 returned non-finite {name}: {val!r}")
    return val


def parse_full_dump(payload: bytes) -> dict[str, Any]:
    """Decode the 139-byte (or >=111-byte) FNIRSI DPS-150 GET ALL (0xFF) frame."""
    if len(payload) < 111:
        raise PowerError(f"DPS-150 0xFF dump too short ({len(payload)} bytes < 111)")
    vin = _require_finite(struct.unpack_from("<f", payload, 0)[0], "vin")
    vset = _require_finite(struct.unpack_from("<f", payload, 4)[0], "vset")
    iset = _require_finite(struct.unpack_from("<f", payload, 8)[0], "iset")
    vout = _require_finite(struct.unpack_from("<f", payload, 12)[0], "vout")
    iout = _require_finite(struct.unpack_from("<f", payload, 16)[0], "iout")
    pout = _require_finite(struct.unpack_from("<f", payload, 20)[0], "pout")
    temp_c = _require_finite(struct.unpack_from("<f", payload, 24)[0], "temp_c")
    ovp = _require_finite(struct.unpack_from("<f", payload, 76)[0], "ovp")
    ocp = _require_finite(struct.unpack_from("<f", payload, 80)[0], "ocp")
    opp = _require_finite(struct.unpack_from("<f", payload, 84)[0], "opp")
    otp = _require_finite(struct.unpack_from("<f", payload, 88)[0], "otp")
    lvp = _require_finite(struct.unpack_from("<f", payload, 92)[0], "lvp")
    ah = _require_finite(struct.unpack_from("<f", payload, 99)[0], "ah")
    wh = _require_finite(struct.unpack_from("<f", payload, 103)[0], "wh")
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
    try:
        from serial.tools import list_ports  # type: ignore[import-untyped]
    except ImportError as exc:
        raise PowerError("pyserial is required for DPS-150 discovery") from exc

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

    return serial.Serial(
        port,
        DPS150_BAUD,
        timeout=0.25,
        write_timeout=1.0,
        rtscts=True,
        exclusive=True,
    )


class Dps150Client:
    """Safe context-managed client for FNIRSI DPS-150 telemetry and output toggle."""

    def __init__(self, port: str, *, serial_factory=None) -> None:
        self.port = port
        self._serial_factory = serial_factory or _open_dps150_serial
        self._ser: Any = None
        self._connected = False

    def _require_open(self) -> Any:
        if self._ser is None:
            raise PowerError("DPS-150 serial port is not open")
        return self._ser

    def _write_exact(self, pkt: bytes) -> None:
        ser = self._require_open()
        written = ser.write(pkt)
        if written is not None and written != len(pkt):
            raise PowerError(f"Short serial write to DPS-150 ({written}/{len(pkt)} bytes)")
        ser.flush()

    def _cleanup(self) -> None:
        ser = self._ser
        if ser is None:
            return
        try:
            if self._connected:
                try:
                    ser.write(build_packet(CMD_CONNECT, 0x00, b"\x00"))
                    ser.flush()
                    time.sleep(0.05)
                except BaseException:
                    pass
        finally:
            self._connected = False
            self._ser = None
            try:
                ser.close()
            except BaseException:
                pass

    def __enter__(self) -> Dps150Client:
        self._ser = self._serial_factory(self.port)
        try:
            self._ser.reset_input_buffer()
            self._write_exact(build_packet(CMD_CONNECT, 0x00, b"\x01"))
            self._connected = True
            time.sleep(0.12)
        except BaseException:
            self._cleanup()
            raise
        return self

    def __exit__(self, *_: object) -> None:
        self._cleanup()

    def read_status(self, *, attempts: int = 3) -> dict[str, Any]:
        """Request and parse a full 0xFF status snapshot (never mutates setpoints)."""
        ser = self._require_open()
        for _ in range(attempts):
            ser.reset_input_buffer()
            self._write_exact(build_packet(CMD_GET, REG_ALL, b"\x00"))
            deadline = time.monotonic() + 0.8
            buf = bytearray()
            while time.monotonic() < deadline:
                chunk = ser.read(512)
                if chunk:
                    buf.extend(chunk)
                    pkts = parse_packets(bytes(buf))
                    for idx, (_cmd, reg, payload) in enumerate(pkts):
                        if reg == REG_ALL and len(payload) >= 111:
                            status = parse_full_dump(payload)
                            # Apply only fresher 0xC3 packets that arrived AFTER 0xFF.
                            for _c2, r2, p2 in pkts[idx + 1 :]:
                                if r2 == REG_LIVE and len(p2) == 12:
                                    v, a, w = struct.unpack("<fff", p2)
                                    v = _require_finite(v, "live_vout")
                                    a = _require_finite(a, "live_iout")
                                    w = _require_finite(w, "live_pout")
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
        self._write_exact(build_packet(CMD_SET, REG_OUTPUT_ENABLE, b"\x01" if on else b"\x00"))
        time.sleep(0.15)
        status = self.read_status()
        if status["output_on"] != on:
            raise PowerError(
                f"DPS-150 output state did not converge to {'ON' if on else 'OFF'} "
                f"(observed output_on={status['output_on']})"
            )
        return status


def power_main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``oc bench power``."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--live",
        action="store_true",
        default=argparse.SUPPRESS,
        help="open DPS-150 serial port",
    )
    common.add_argument(
        "--port",
        default=argparse.SUPPRESS,
        help="explicit serial device (overrides 2E3C:5740 auto-discovery)",
    )

    parser = argparse.ArgumentParser(
        prog="oc bench power",
        description=(
            "Read telemetry or toggle DC output on the FNIRSI DPS-150 12 V B+ supply. "
            "Dry-run by default; pass --live to open the serial port. "
            "Voltage/current setpoints are strictly read-only."
        ),
        parents=[common],
    )
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser(
        "status", parents=[common], help="read live voltage, current, power, temp, and limits"
    )
    sub.add_parser(
        "on", parents=[common], help="enable DPS-150 DC output (keeps existing voltage setpoint)"
    )
    sub.add_parser("off", parents=[common], help="disable DPS-150 DC output (hard 12 V B+ cut)")

    p_cyc = sub.add_parser(
        "cycle", parents=[common], help="hard power-cycle 12 V B+ (off -> wait -> on)"
    )
    p_cyc.add_argument(
        "--off-seconds",
        type=float,
        default=5.0,
        help="seconds to hold B+ OFF before re-enabling (default: 5.0)",
    )

    p_samp = sub.add_parser(
        "sample", parents=[common], help="sample live V/A/W telemetry over time"
    )
    p_samp.add_argument(
        "--duration", type=float, default=10.0, help="sampling duration in seconds (default: 10.0)"
    )
    p_samp.add_argument(
        "--interval", type=float, default=0.5, help="seconds between samples (default: 0.5)"
    )
    p_samp.add_argument("--output", type=Path, default=None, help="optional CSV path for samples")

    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    live = bool(getattr(args, "live", False))
    explicit_port = getattr(args, "port", None)

    if args.action == "cycle" and not (0.5 <= args.off_seconds <= 120.0):
        parser.error("--off-seconds must be between 0.5 and 120.0")
    if args.action == "sample":
        if not (0.5 <= args.duration <= 3600.0):
            parser.error("--duration must be between 0.5 and 3600.0")
        if not (0.1 <= args.interval <= 60.0):
            parser.error("--interval must be between 0.1 and 60.0")

    if not live:
        preview: dict[str, Any] = {
            "outcome": "dry_run_not_executed",
            "live": False,
            "action": args.action,
            "port": explicit_port or os.environ.get("OC_DPS150_PORT") or "auto(2E3C:5740)",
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

    prev_sigterm = _install_sigterm_as_keyboard_interrupt()
    bplus_left_off = False
    try:
        if args.action == "sample" and args.output is not None:
            if args.output.exists() and args.output.is_dir():
                raise PowerError(f"--output path is a directory: {args.output}")
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("a", encoding="utf-8"):
                pass

        port = discover_dps150_port(explicit_port)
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
                    bplus_left_off = True
                    time.sleep(args.off_seconds)
                    on_st = psu.set_output(True)
                    bplus_left_off = False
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
    except (PowerError, LockError, OSError, KeyboardInterrupt) as exc:
        if bplus_left_off:
            print(
                json.dumps(
                    {
                        "outcome": "unknown",
                        "bplus_left_off": True,
                        "error": f"{type(exc).__name__}: {exc}",
                    },
                    indent=2,
                )
            )
            return 2
        print(json.dumps({"outcome": "error", "error": f"{type(exc).__name__}: {exc}"}, indent=2))
        return 1
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
    return 1
