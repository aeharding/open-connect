"""Host-side bench operations: LCUS-1 ACC relay, RAM clock sync, and watchdog flight recorder."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from open_connect.session import AdapterLock

RELAY_ON = b"\xa0\x01\x01\xa2"
RELAY_OFF = b"\xa0\x01\x00\xa1"
RELAY_VID = 0x1A86
RELAY_PID = 0x7523

DEFAULT_SSH_HOST = "cmu-bench"
DEFAULT_SSH_CONFIG_REL = Path(".bench-state/replacement-ssh.conf")

DEFAULT_SERVICES = (
    "L_jciAAPA",
    "aap_service",
    "BdsMainThread",
    "L_jciBCA",
    "L_jciCARPLAY",
    "carplayd",
)
ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
PROC_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$")
UUID_RE = re.compile(r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")

WATCHDOG_PATTERNS = (
    re.compile(r"didn't respond in \d+ milliseconds", re.IGNORECASE),
    re.compile(r"has not responded,\s*killing its process", re.IGNORECASE),
    re.compile(r"SM_StopServiceWithKillTimeout"),
    re.compile(r"was not stopped during timeout", re.IGNORECASE),
    re.compile(r"terminated due to signal \d+", re.IGNORECASE),
    re.compile(r'configured as reset_board="yes" exited'),
    re.compile(r"SM has to stop pinging watchdog now"),
)
WATCHDOG_PID_RE = re.compile(r"(?:\bpid:\s*|\{Pid:)([1-9][0-9]*)")
WATCHDOG_SVC_PID_RE = re.compile(r'Process "[^"]+" \(([1-9][0-9]*)\)')
WATCHDOG_SVC_NAME_RE = re.compile(
    r'(?:Service \[\d+\]\s+|\{Service:|Process ")([A-Za-z0-9_][A-Za-z0-9_.-]{0,31})'
)

REMOTE_ENV = "export PATH=/usr/bin:/bin:/usr/sbin:/sbin LC_ALL=C; "
RO_CHECK = (
    """awk '$1=="/dev/ffx01p1"&&$2=="/"&&$3=="relfs"{n++;m=$4}"""
    """END{exit !(n==1&&m=="ro,noatime")}' /proc/mounts || exit 70"""
)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_default_ssh_config(explicit: Path | None) -> Path | None:
    """Return explicit SSH config if given, else .bench-state/replacement-ssh.conf if present."""
    if explicit is not None:
        return explicit
    candidate = Path.cwd() / DEFAULT_SSH_CONFIG_REL
    return candidate if candidate.is_file() else None


def validate_host(host: str) -> str:
    if not ALIAS_RE.fullmatch(host):
        raise ValueError(f"invalid SSH host alias: {host!r}")
    return host


def validate_processes(processes: list[str]) -> list[str]:
    cleaned: list[str] = []
    for name in processes:
        if not PROC_RE.fullmatch(name):
            raise ValueError(f"invalid process name: {name!r}")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def build_ssh_command(
    host: str, ssh_config: Path | None, remote_cmd: str, keepalive: bool = False
) -> list[str]:
    validate_host(host)
    cmd = [
        "ssh",
        "-T",
        "-oBatchMode=yes",
        "-oStrictHostKeyChecking=yes",
        "-oConnectTimeout=5",
        "-oControlMaster=no",
        "-oControlPath=none",
    ]
    if keepalive:
        cmd += ["-oServerAliveInterval=5", "-oServerAliveCountMax=2"]
    if ssh_config is not None:
        cmd += ["-F", str(ssh_config)]
    cmd += [host, remote_cmd]
    return cmd


def _terminate_and_reap(proc: subprocess.Popen[bytes], grace: float = 2.0) -> None:
    if proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
    else:
        try:
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass


def run_ssh_bytes(
    host: str,
    ssh_config: Path | None,
    remote_cmd: str,
    timeout: float = 10.0,
    active_procs: set[subprocess.Popen[bytes]] | None = None,
    procs_lock: threading.Lock | None = None,
) -> tuple[int, bytes, bytes]:
    cmd = build_ssh_command(host, ssh_config, remote_cmd)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if active_procs is not None and procs_lock is not None:
        with procs_lock:
            active_procs.add(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err
    except subprocess.TimeoutExpired:
        _terminate_and_reap(proc, grace=1.0)
        try:
            out, err = proc.communicate(timeout=1.0)
        except Exception:
            out, err = b"", b""
        return 124, out, err
    except BaseException:
        _terminate_and_reap(proc, grace=1.0)
        raise
    finally:
        if active_procs is not None and procs_lock is not None:
            with procs_lock:
                active_procs.discard(proc)


def run_ssh(
    host: str,
    ssh_config: Path | None,
    remote_cmd: str,
    timeout: float = 10.0,
    active_procs: set[subprocess.Popen[bytes]] | None = None,
    procs_lock: threading.Lock | None = None,
) -> tuple[int, str, str]:
    rc, out_b, err_b = run_ssh_bytes(
        host,
        ssh_config,
        remote_cmd,
        timeout=timeout,
        active_procs=active_procs,
        procs_lock=procs_lock,
    )
    return rc, out_b.decode("utf-8", "replace"), err_b.decode("utf-8", "replace")


def discover_relay_port() -> str:
    from serial.tools import list_ports

    matches = [
        p.device
        for p in list_ports.comports()
        if getattr(p, "vid", None) == RELAY_VID and getattr(p, "pid", None) == RELAY_PID
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise RuntimeError(
            "no LCUS-1 relay (VID:PID 1A86:7523) found; pass --port or set OC_ACC_RELAY_PORT"
        )
    raise RuntimeError(
        f"multiple 1A86:7523 serial ports found ({', '.join(matches)}); pass --port explicitly"
    )


def send_relay_state(port: str, on: bool, on_written: Callable[[], None] | None = None) -> None:
    import serial

    frame = RELAY_ON if on else RELAY_OFF
    with serial.Serial(port, 9600, timeout=1, write_timeout=1, exclusive=True) as ser:
        written = ser.write(frame)
        if written != len(frame):
            raise OSError(f"short write to ACC relay ({written}/{len(frame)} bytes)")
        ser.flush()
        if on_written is not None:
            on_written()
        time.sleep(0.3)


def acc_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="oc bench acc",
        description="Control the bench LCUS-1 USB-C ACC relay (9600 8N1 via pyserial).",
    )
    parser.add_argument("action", choices=("on", "off", "cycle"))
    parser.add_argument(
        "--port",
        default=os.environ.get("OC_ACC_RELAY_PORT") or None,
        help="serial device path (defaults to OC_ACC_RELAY_PORT or unique VID:PID 1A86:7523)",
    )
    parser.add_argument(
        "--off-seconds",
        type=float,
        default=40.0,
        help="seconds to hold ACC OFF during cycle (default: 40; >=15 required for cold shutdown)",
    )
    parser.add_argument(
        "--allow-short",
        action="store_true",
        help="allow --off-seconds < 15 (may trigger QuickStart resume instead of cold shutdown)",
    )
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)

    if not 0 < args.off_seconds <= 600:
        parser.error("--off-seconds must be > 0 and <= 600")
    if args.action == "cycle" and args.off_seconds < 15.0 and not args.allow_short:
        parser.error(
            "--off-seconds < 15 may not allow full CMU shutdown; use >= 15 or pass --allow-short"
        )

    if not args.live:
        print(
            json.dumps(
                {
                    "outcome": "dry_run_not_executed",
                    "action": args.action,
                    "port": args.port or "auto (VID:PID 1A86:7523)",
                    "off_seconds": args.off_seconds if args.action == "cycle" else None,
                    "opens_port": False,
                }
            )
        )
        return 0

    phase = "init"
    port = args.port
    try:
        port = port or discover_relay_port()
        if args.action == "on":
            phase = "sending_on"
            send_relay_state(port, True)
            phase = "after_on"
        elif args.action == "off":
            phase = "sending_off"
            send_relay_state(port, False)
            phase = "after_off"
        else:

            def _mark_after_off() -> None:
                nonlocal phase
                phase = "after_off"

            phase = "sending_off"
            send_relay_state(port, False, on_written=_mark_after_off)
            phase = "after_off"
            time.sleep(args.off_seconds)
            phase = "sending_on"
            send_relay_state(port, True)
            phase = "after_on"
    except (Exception, KeyboardInterrupt) as exc:
        acc_left_off = args.action == "cycle" and phase in ("after_off", "sending_on")
        print(
            json.dumps(
                {
                    "outcome": "unknown" if acc_left_off else "failed",
                    "action": args.action,
                    "port": port,
                    "phase": phase,
                    "acc_left_off": acc_left_off,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
        )
        return 2 if acc_left_off else 1

    print(
        json.dumps(
            {
                "outcome": "ok",
                "action": args.action,
                "port": port,
                "phase": phase,
                "off_seconds": args.off_seconds if args.action == "cycle" else None,
                "timestamp_utc": utc_now(),
            }
        )
    )
    return 0


def sync_time_once(
    host: str,
    ssh_config: Path | None,
    active_procs: set[subprocess.Popen[bytes]] | None = None,
    procs_lock: threading.Lock | None = None,
) -> dict[str, str]:
    target_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    remote = (
        f"{REMOTE_ENV}set -eu; {RO_CHECK}; "
        f'before=$(date -u "+%Y-%m-%dT%H:%M:%SZ"); '
        f"date -u -s {shlex.quote(target_utc)} >/dev/null; "
        f'after=$(date -u "+%Y-%m-%dT%H:%M:%SZ"); '
        f"{RO_CHECK}; "
        f'printf "BEFORE=%s\\nAFTER=%s\\n" "$before" "$after"'
    )
    rc, out, err = run_ssh(
        host, ssh_config, remote, timeout=10.0, active_procs=active_procs, procs_lock=procs_lock
    )
    before = after = None
    for line in out.splitlines():
        if line.startswith("BEFORE="):
            before = line.split("=", 1)[1].strip()
        elif line.startswith("AFTER="):
            after = line.split("=", 1)[1].strip()
    if rc != 0 or not before or not after:
        raise RuntimeError(f"sync-time failed (rc={rc}): {(err or out).strip()}")
    return {
        "host_utc": target_utc.replace(" ", "T") + "Z",
        "cmu_before_utc": before,
        "cmu_after_utc": after,
    }


def sync_time_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="oc bench sync-time",
        description="Sync CMU RAM clock from host UTC over SSH (zero flash writes; keeps AA TLS valid).",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_SSH_HOST,
        help=f"trusted SSH host alias (default: {DEFAULT_SSH_HOST})",
    )
    parser.add_argument(
        "--ssh-config",
        type=Path,
        default=None,
        help=f"SSH config path (defaults to {DEFAULT_SSH_CONFIG_REL} if present)",
    )
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)

    try:
        validate_host(args.host)
    except ValueError as exc:
        parser.error(str(exc))
    if args.ssh_config is not None and not args.ssh_config.is_file():
        parser.error(f"ssh config does not exist: {args.ssh_config}")
    ssh_cfg = resolve_default_ssh_config(args.ssh_config)

    if not args.live:
        print(
            json.dumps(
                {
                    "outcome": "dry_run_not_executed",
                    "opens_ssh": False,
                    "host": args.host,
                    "ssh_config": str(ssh_cfg) if ssh_cfg else None,
                    "modifies_flash": False,
                }
            )
        )
        return 0

    try:
        res = sync_time_once(args.host, ssh_cfg)
    except Exception as exc:
        print(
            json.dumps(
                {
                    "outcome": "failed",
                    "host": args.host,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
        )
        return 1

    print(json.dumps({"outcome": "synced", "host": args.host, **res}))
    return 0


def match_watchdog_line(line: str) -> tuple[bool, list[int], list[str]]:
    matched = any(p.search(line) for p in WATCHDOG_PATTERNS)
    if not matched:
        return False, [], []
    pids: list[int] = []
    for regex in (WATCHDOG_PID_RE, WATCHDOG_SVC_PID_RE):
        for m in regex.finditer(line):
            pid = int(m.group(1))
            if pid not in pids:
                pids.append(pid)
    svc_names: list[str] = []
    for m in WATCHDOG_SVC_NAME_RE.finditer(line):
        raw_name = m.group(1)
        candidates = [raw_name[:15]]
        if not raw_name.startswith("L_"):
            candidates.append(f"L_{raw_name}"[:15])
        for cand in candidates:
            if PROC_RE.fullmatch(cand) and cand not in svc_names:
                svc_names.append(cand)
    return True, pids, svc_names


def forensic_snapshot_script(
    services: list[str], extra_pids: list[int] | None = None, include_feature_md5: bool = True
) -> str:
    """Low-fork POSIX shell forensic dump prioritizing target PIDs before slower system sections."""
    pid_list = " ".join(str(p) for p in (extra_pids or []) if p > 0)
    md5_block = (
        'echo "=== FEATURE_MD5 ==="\n'
        'for f in /tmp/open-connect/feature/*; do [ -f "$f" ] && md5sum "$f"; done 2>/dev/null || true\n'
        if include_feature_md5
        else ""
    )
    return (
        f"{REMOTE_ENV}\n"
        'echo "=== CAPTURE_UTC === $(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null)"\n'
        'echo "=== UPTIME ==="\n'
        "cat /proc/uptime 2>/dev/null\n"
        'echo "=== BOOT_ID ==="\n'
        "cat /proc/sys/kernel/random/boot_id 2>/dev/null\n"
        f"pids={shlex.quote(pid_list)}\n"
        f"want={shlex.quote(' ' + ' '.join(services) + ' ')}\n"
        "for d in /proc/[0-9]*; do\n"
        '  [ -r "$d/comm" ] || continue\n'
        '  IFS= read -r c < "$d/comm" 2>/dev/null || continue\n'
        '  case "$want" in\n'
        '    *" $c "*)\n'
        "      p=${d#/proc/}\n"
        '      case " $pids " in *" $p "*) ;; *) pids="$pids $p" ;; esac\n'
        "      ;;\n"
        "  esac\n"
        "done\n"
        'echo "=== TARGET_PIDS === $pids"\n'
        "for pid in $pids; do\n"
        '  [ -d "/proc/$pid" ] || continue\n'
        '  pcomm=""; IFS= read -r pcomm < "/proc/$pid/comm" 2>/dev/null || true\n'
        '  echo "=== PROCESS $pid ($pcomm) ==="\n'
        "  for t in /proc/$pid/task/*; do\n"
        '    [ -d "$t" ] || continue\n'
        "    tid=${t##*/}\n"
        '    comm=""; IFS= read -r comm < "$t/comm" 2>/dev/null || true\n'
        '    wchan=""; IFS= read -r wchan < "$t/wchan" 2>/dev/null || true\n'
        '    statline=""; IFS= read -r statline < "$t/stat" 2>/dev/null || true\n'
        '    echo "TID=$tid comm=[$comm] wchan=[$wchan]"\n'
        '    echo "  stat=$statline"\n'
        '    if [ -r "$t/status" ]; then\n'
        '      echo "  status:"\n'
        "      while IFS= read -r sl; do\n"
        '        case "$sl" in\n'
        "          State:*|voluntary_ctxt_switches:*|nonvoluntary_ctxt_switches:*|SigPnd:*|ShdPnd:*|SigBlk:*)\n"
        '            echo "    $sl" ;;\n'
        "        esac\n"
        '      done < "$t/status" 2>/dev/null\n'
        "    fi\n"
        '    if [ -r "$t/stack" ]; then\n'
        '      echo "  stack:"\n'
        "      n=0\n"
        '      while IFS= read -r st && [ "$n" -lt 12 ]; do\n'
        '        echo "    $st"\n'
        "        n=$((n + 1))\n"
        '      done < "$t/stack" 2>/dev/null\n'
        "    fi\n"
        "  done\n"
        '  echo "=== FDS $pid ==="\n'
        '  ls -la "/proc/$pid/fd" 2>/dev/null\n'
        '  echo "=== MAPS $pid ==="\n'
        '  cat "/proc/$pid/maps" 2>/dev/null\n'
        "done\n"
        'echo "=== IPCS_Q ==="\n'
        "ipcs -q 2>/dev/null || true\n"
        'echo "=== PROC_NET_TCP ==="\n'
        "cat /proc/net/tcp 2>/dev/null || true\n"
        'echo "=== MEMINFO ==="\n'
        "head -n 12 /proc/meminfo 2>/dev/null || true\n" + md5_block + 'echo "=== DMESG_TAIL ==="\n'
        "dmesg 2>/dev/null | tail -n 60 || true\n"
    )


def parse_uptime(text: str) -> float | None:
    for line in text.splitlines():
        m = re.match(r"^\s*(\d+\.\d+)\s+\d+\.\d+\s*$", line)
        if m:
            return float(m.group(1))
    return None


def parse_boot_id(text: str) -> str | None:
    for line in text.splitlines():
        cand = line.strip()
        if UUID_RE.fullmatch(cand):
            return cand
    return None


def open_uart_readonly(port: str):
    """Open UART strictly read-only with exclusive lock and RTS/DTR inactive before open()."""
    import serial

    ser = serial.Serial(
        port=None,
        baudrate=115200,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        timeout=0.25,
        write_timeout=1.0,
        xonxoff=False,
        rtscts=False,
        dsrdtr=False,
        exclusive=True,
    )
    ser.dtr = False
    ser.rts = False
    ser.port = port
    ser.open()
    return ser


class BenchWatcher:
    """Streams running_log across reboots, captures watchdog forensics, and archives saved_logs."""

    MAX_CONCURRENT_TRIGGERS = 2

    def __init__(
        self,
        host: str,
        ssh_config: Path | None,
        bundle: Path,
        services: list[str],
        do_sync_time: bool = False,
        uart_port: str | None = None,
        seconds: float | None = None,
        owner: str | None = None,
    ) -> None:
        self.host = host
        self.ssh_config = ssh_config
        self.bundle = bundle
        self.services = services
        self.do_sync_time = do_sync_time
        self.uart_port = uart_port
        self.seconds = seconds
        self.owner = owner or f"oc-watch-{os.getpid()}"
        self.stop_event = threading.Event()
        self.events_lock = threading.Lock()
        self.procs_lock = threading.Lock()
        self._harvest_lock = threading.Lock()
        self.active_procs: set[subprocess.Popen[bytes]] = set()
        self.seen_saved_logs: set[str] | None = None
        self.last_error_log_lines: int | None = None
        self.boot_index = 0
        self.total_watchdog_triggers = 0
        self.uart_bytes_captured = 0
        self.boot_summaries: list[dict[str, object]] = []
        self._uart_thread: threading.Thread | None = None
        self._active_boot: dict[str, object] | None = None
        self._seen_boot_ids: set[str] = set()

    def record_event(self, kind: str, **fields: object) -> None:
        entry = {"ts_utc": utc_now(), "kind": kind, **fields}
        line = json.dumps(entry, sort_keys=True) + "\n"
        with self.events_lock:
            with (self.bundle / "events.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(line)

    def _cancel_active_procs(self) -> None:
        with self.procs_lock:
            procs = list(self.active_procs)
        for p in procs:
            _terminate_and_reap(p, grace=1.0)

    def _uart_reader(self) -> None:
        uart_path = self.bundle / "uart.log"
        assert self.uart_port is not None
        try:
            with AdapterLock(owner=self.owner, purpose="bench watch uart"):
                while not self.stop_event.is_set():
                    ser = None
                    try:
                        ser = open_uart_readonly(self.uart_port)
                        self.record_event("uart_opened", port=self.uart_port)
                        with uart_path.open("ab") as fh:
                            while not self.stop_event.is_set():
                                chunk = ser.read(4096)
                                if chunk:
                                    fh.write(chunk)
                                    fh.flush()
                                    self.uart_bytes_captured += len(chunk)
                    except Exception as exc:
                        self.record_event(
                            "uart_error",
                            port=self.uart_port,
                            error=f"{type(exc).__name__}: {exc}",
                        )
                        self.stop_event.wait(2.0)
                    finally:
                        if ser is not None:
                            try:
                                ser.close()
                            except Exception:
                                pass
        except Exception as exc:
            self.record_event(
                "uart_lock_error",
                port=self.uart_port,
                error=f"{type(exc).__name__}: {exc}",
            )

    def _capture_snapshot(
        self,
        out_path: Path,
        expected_boot_id: str,
        extra_pids: list[int] | None = None,
        extra_services: list[str] | None = None,
        reason: str = "",
        include_feature_md5: bool = True,
    ) -> dict[str, object]:
        try:
            svcs = list(self.services)
            for s in extra_services or []:
                if s not in svcs:
                    svcs.append(s)
            script = forensic_snapshot_script(
                svcs, extra_pids, include_feature_md5=include_feature_md5
            )
            rc, out, err = run_ssh(
                self.host,
                self.ssh_config,
                script,
                timeout=12.0,
                active_procs=self.active_procs,
                procs_lock=self.procs_lock,
            )
            out_path.write_text(out + (f"\n=== STDERR ===\n{err}" if err else ""), encoding="utf-8")
            snap_boot = parse_boot_id(out)
            info: dict[str, object] = {
                "path": str(out_path.relative_to(self.bundle)),
                "reason": reason,
                "rc": rc,
                "uptime_s": parse_uptime(out),
                "boot_id": snap_boot,
                "boot_id_matched": (snap_boot == expected_boot_id) if snap_boot else False,
                "extra_pids": extra_pids or [],
            }
            self.record_event("snapshot", **info)
            return info
        except Exception as exc:
            err_info: dict[str, object] = {
                "path": str(out_path.relative_to(self.bundle)),
                "reason": reason,
                "rc": -1,
                "error": f"{type(exc).__name__}: {exc}",
            }
            self.record_event("snapshot_error", **err_info)
            return err_info

    def _harvest_persistent_logs(
        self,
        dest_dir: Path,
        deadline: float | None = None,
        boot_stop: threading.Event | None = None,
    ) -> dict[str, object]:
        def _is_cancelled() -> bool:
            return (
                self.stop_event.is_set()
                or (boot_stop is not None and boot_stop.is_set())
                or (deadline is not None and time.monotonic() >= deadline)
            )

        if _is_cancelled():
            return {
                "archived_tarballs": [],
                "error_log_delta_lines": 0,
                "complete": False,
                "cancelled": True,
            }

        if not self._harvest_lock.acquire(blocking=False):
            return {
                "archived_tarballs": [],
                "error_log_delta_lines": 0,
                "complete": False,
                "busy": True,
            }
        try:
            dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            probe_cmd = (
                f"{REMOTE_ENV}"
                "if [ -d /data_persist/log/saved_logs ]; then "
                "echo '===SAVED_OK==='; ls -1 /data_persist/log/saved_logs/ 2>/dev/null; "
                "else echo '===SAVED_UNAVAIL==='; fi; "
                "if [ -f /data_persist/log/error_logs/log ]; then "
                "echo '===ERR_OK==='; wc -l /data_persist/log/error_logs/log 2>/dev/null; "
                "else echo '===ERR_UNAVAIL==='; fi"
            )
            rc, out, err = run_ssh(
                self.host,
                self.ssh_config,
                probe_cmd,
                timeout=8.0,
                active_procs=self.active_procs,
                procs_lock=self.procs_lock,
            )
            if rc != 0:
                self.record_event("harvest_probe_error", rc=rc, error=err.strip()[:300])
                return {
                    "archived_tarballs": [],
                    "error_log_delta_lines": 0,
                    "probe_rc": rc,
                    "complete": False,
                }

            saved_ok = False
            err_ok = False
            files: list[str] = []
            err_lines: int | None = None
            section = ""
            for line in out.splitlines():
                s = line.strip()
                if s in (
                    "===SAVED_OK===",
                    "===SAVED_UNAVAIL===",
                    "===ERR_OK===",
                    "===ERR_UNAVAIL===",
                ):
                    section = s
                    if s == "===SAVED_OK===":
                        saved_ok = True
                    elif s == "===ERR_OK===":
                        err_ok = True
                    continue
                if section == "===SAVED_OK===":
                    if s.endswith(".tar.bz2") or s.endswith(".tar.gz"):
                        files.append(s)
                elif section == "===ERR_OK===":
                    parts = s.split()
                    if parts and parts[0].isdigit():
                        err_lines = int(parts[0])

            archived: list[str] = []
            cancelled = False
            tarball_errors = 0
            if saved_ok:
                if self.seen_saved_logs is None:
                    self.seen_saved_logs = set(files)
                else:
                    new_files = [f for f in files if f not in self.seen_saved_logs]
                    for name in new_files:
                        if _is_cancelled():
                            cancelled = True
                            break
                        if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
                            continue
                        rc_f, raw_b, err_b = run_ssh_bytes(
                            self.host,
                            self.ssh_config,
                            f"{REMOTE_ENV}cat /data_persist/log/saved_logs/{shlex.quote(name)}",
                            timeout=15.0,
                            active_procs=self.active_procs,
                            procs_lock=self.procs_lock,
                        )
                        if rc_f == 0 and raw_b:
                            (dest_dir / name).write_bytes(raw_b)
                            archived.append(name)
                            self.seen_saved_logs.add(name)
                        else:
                            tarball_errors += 1
                            self.record_event(
                                "tarball_fetch_error",
                                name=name,
                                rc=rc_f,
                                error=err_b.decode("utf-8", "replace").strip()[:300],
                            )
                            if _is_cancelled():
                                cancelled = True
                                break

            delta_lines = 0
            delta_error = False
            if err_ok and err_lines is not None:
                if self.last_error_log_lines is None:
                    self.last_error_log_lines = err_lines
                elif err_lines == self.last_error_log_lines:
                    pass
                elif cancelled or _is_cancelled():
                    cancelled = True
                elif err_lines > self.last_error_log_lines:
                    start = self.last_error_log_lines + 1
                    rc_d, delta, err_d = run_ssh(
                        self.host,
                        self.ssh_config,
                        f"{REMOTE_ENV}sed -n '{start},{err_lines}p' /data_persist/log/error_logs/log",
                        timeout=8.0,
                        active_procs=self.active_procs,
                        procs_lock=self.procs_lock,
                    )
                    if rc_d == 0:
                        if delta:
                            (dest_dir / "error_log_delta.txt").write_text(delta, encoding="utf-8")
                            delta_lines = len(delta.splitlines())
                        self.last_error_log_lines = err_lines
                    else:
                        delta_error = True
                        self.record_event(
                            "error_log_delta_error", rc=rc_d, error=err_d.strip()[:300]
                        )
                elif err_lines > 0:
                    rc_d, delta, err_d = run_ssh(
                        self.host,
                        self.ssh_config,
                        f"{REMOTE_ENV}tail -n 200 /data_persist/log/error_logs/log",
                        timeout=8.0,
                        active_procs=self.active_procs,
                        procs_lock=self.procs_lock,
                    )
                    if rc_d == 0:
                        if delta:
                            (dest_dir / "error_log_rotated_tail.txt").write_text(
                                delta, encoding="utf-8"
                            )
                            delta_lines = len(delta.splitlines())
                        self.last_error_log_lines = err_lines
                    else:
                        delta_error = True
                        self.record_event(
                            "error_log_delta_error", rc=rc_d, error=err_d.strip()[:300]
                        )

            complete = bool(saved_ok and not cancelled and tarball_errors == 0 and not delta_error)
            result: dict[str, object] = {
                "archived_tarballs": archived,
                "error_log_delta_lines": delta_lines,
                "complete": complete,
                "cancelled": cancelled,
            }
            if archived or delta_lines:
                self.record_event("post_reboot_harvest", **result)
            return result
        finally:
            self._harvest_lock.release()

    def _watch_one_boot(
        self, boot_id: str, uptime_s: float | None, deadline: float | None
    ) -> float:
        """Stream running_log for boot_id; returns elapsed seconds of the stream."""
        probe_mono = time.monotonic()
        prev = self._active_boot
        is_reattach = False
        if prev is not None and prev["boot_id"] == boot_id:
            prev_uptime = prev.get("_last_uptime_s")
            prev_start_mono = prev.get("_boot_start_mono")
            if uptime_s is not None and isinstance(prev_uptime, (int, float)):
                # Linux 3.0.35 on the i.MX6 can emit identical /proc/sys/kernel/random/boot_id
                # UUIDs on separate cold boots due to tiny early-boot entropy. Only treat a
                # matching boot_id as a same-boot SSH reattach when it matches the immediately
                # preceding boot, uptime has not reset backwards, and estimated boot start time
                # has not jumped forward across a reboot.
                if uptime_s < float(prev_uptime) - 2.0:
                    is_reattach = False
                elif isinstance(prev_start_mono, (int, float)):
                    new_start_mono = probe_mono - uptime_s
                    is_reattach = (new_start_mono - float(prev_start_mono)) <= 15.0
                else:
                    is_reattach = True
            else:
                is_reattach = True

        is_new_boot = not is_reattach
        if is_new_boot:
            boot_id_collision = boot_id in self._seen_boot_ids
            self._seen_boot_ids.add(boot_id)
            self.boot_index += 1
            boot_dir = self.bundle / f"boot-{self.boot_index:03d}-{boot_id[:8]}"
            boot_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            state: dict[str, object] = {
                "boot_index": self.boot_index,
                "boot_id": boot_id,
                "boot_dir": boot_dir,
                "first_uptime_s": uptime_s,
                "_last_uptime_s": uptime_s,
                "_boot_start_mono": (probe_mono - uptime_s) if uptime_s is not None else None,
                "lines_seen": 0,
                "trigger_seq": 0,
                "triggers": [],
                "sync_time": None,
                "early_snap0": None,
                "early_snap1": None,
                "post_reboot_harvest": None,
                "reattach_count": 0,
            }
            if boot_id_collision:
                state["boot_id_collision"] = True
            self._active_boot = state
            self.boot_summaries.append(state)
            ev_fields: dict[str, object] = {
                "boot_index": self.boot_index,
                "boot_id": boot_id,
                "uptime_s": uptime_s,
            }
            if boot_id_collision:
                ev_fields["boot_id_collision"] = True
            self.record_event("boot_connected", **ev_fields)
        else:
            assert prev is not None
            state = prev
            boot_dir = state["boot_dir"]
            assert isinstance(boot_dir, Path)
            if uptime_s is not None:
                prev_u = state.get("_last_uptime_s")
                state["_last_uptime_s"] = (
                    max(float(prev_u), uptime_s) if isinstance(prev_u, (int, float)) else uptime_s
                )
                if state.get("_boot_start_mono") is None:
                    state["_boot_start_mono"] = probe_mono - uptime_s
            state["reattach_count"] = int(state["reattach_count"]) + 1
            self.record_event(
                "boot_reattach",
                boot_index=state["boot_index"],
                boot_id=boot_id,
                uptime_s=uptime_s,
                resume_line=int(state["lines_seen"]) + 1,
            )

        boot_stop = threading.Event()
        bg_threads: list[threading.Thread] = []
        trigger_sem = threading.Semaphore(self.MAX_CONCURRENT_TRIGGERS)

        start_line = int(state["lines_seen"]) + 1
        tail_cmd = build_ssh_command(
            self.host,
            self.ssh_config,
            f"{REMOTE_ENV}if [ -r /var/log/running_log/log ]; then "
            f"exec tail -n +{start_line} -f /var/log/running_log/log; "
            "else echo 'RUNNING_LOG_UNAVAILABLE' >&2; exit 44; fi",
            keepalive=True,
        )

        # Start tail -f FIRST so streaming and watchdog triggers have zero startup delay.
        stream_t0 = time.monotonic()
        stream_elapsed = 0.0
        stderr_fh = None
        proc: subprocess.Popen[bytes] | None = None
        timer_thread: threading.Thread | None = None
        last_trigger_mono = 0.0
        recent_pids: set[int] = set()
        trigger_threads: list[threading.Thread] = []
        triggers = state["triggers"]
        assert isinstance(triggers, list)

        def _setup_cancelled() -> bool:
            return (
                boot_stop.is_set()
                or self.stop_event.is_set()
                or (deadline is not None and time.monotonic() >= deadline)
            )

        def _harvest_complete() -> bool:
            h = state.get("post_reboot_harvest")
            return isinstance(h, dict) and bool(h.get("complete"))

        def launch_trigger_snap(line_text: str, pids: list[int], extra_svcs: list[str]) -> None:
            if not trigger_sem.acquire(blocking=False):
                self.record_event(
                    "watchdog_trigger_throttled",
                    boot_index=state["boot_index"],
                    pids=pids,
                    line=line_text,
                )
                return
            state["trigger_seq"] = int(state["trigger_seq"]) + 1
            seq = int(state["trigger_seq"])
            out_file = boot_dir / f"watchdog_snap_{seq:02d}.txt"
            self.record_event(
                "watchdog_trigger",
                boot_index=state["boot_index"],
                seq=seq,
                pids=pids,
                services=extra_svcs,
                line=line_text,
            )

            def _run_trig() -> None:
                try:
                    self._capture_snapshot(
                        out_file,
                        expected_boot_id=boot_id,
                        extra_pids=pids,
                        extra_services=extra_svcs,
                        reason=f"watchdog_trigger_{seq}",
                        include_feature_md5=False,
                    )
                finally:
                    trigger_sem.release()

            t = threading.Thread(target=_run_trig, daemon=True)
            t.start()
            trigger_threads.append(t)

        try:
            stderr_fh = (boot_dir / "tail_ssh.stderr").open("ab")
            proc = subprocess.Popen(
                tail_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=stderr_fh,
            )

            if is_new_boot or (
                not _harvest_complete()
                or (self.do_sync_time and state["sync_time"] is None)
                or state["early_snap0"] is None
            ):

                def boot_setup_worker() -> None:
                    try:
                        # Run time-sensitive clock sync and early snapshot BEFORE potentially
                        # multi-MB crash tarball downloads.
                        if (
                            self.do_sync_time
                            and state["sync_time"] is None
                            and not _setup_cancelled()
                        ):
                            try:
                                sync_info = sync_time_once(
                                    self.host,
                                    self.ssh_config,
                                    active_procs=self.active_procs,
                                    procs_lock=self.procs_lock,
                                )
                                state["sync_time"] = sync_info
                                self.record_event("sync_time", **sync_info)
                            except Exception as exc:
                                self.record_event(
                                    "sync_time_error", error=f"{type(exc).__name__}: {exc}"
                                )
                        if state["early_snap0"] is None and not _setup_cancelled():
                            snap = self._capture_snapshot(
                                boot_dir / "early_snap0.txt",
                                expected_boot_id=boot_id,
                                reason="boot_connect",
                                include_feature_md5=True,
                            )
                            if snap.get("rc") == 0:
                                state["early_snap0"] = snap
                        if not _harvest_complete() and not _setup_cancelled():
                            harvest = self._harvest_persistent_logs(
                                boot_dir / "post_reboot",
                                deadline=deadline,
                                boot_stop=boot_stop,
                            )
                            prev = state.get("post_reboot_harvest")
                            prev_tarballs = (
                                list(prev["archived_tarballs"]) if isinstance(prev, dict) else []
                            )
                            prev_delta = (
                                int(prev["error_log_delta_lines"]) if isinstance(prev, dict) else 0
                            )
                            new_tarballs = harvest.get("archived_tarballs", [])
                            assert isinstance(new_tarballs, list)
                            merged_tarballs = prev_tarballs + [
                                t for t in new_tarballs if t not in prev_tarballs
                            ]
                            state["post_reboot_harvest"] = {
                                "archived_tarballs": merged_tarballs,
                                "error_log_delta_lines": prev_delta
                                + int(harvest.get("error_log_delta_lines", 0)),
                                "complete": bool(harvest.get("complete", False)),
                            }
                    except Exception as exc:
                        self.record_event("boot_setup_error", error=f"{type(exc).__name__}: {exc}")

                t_setup = threading.Thread(target=boot_setup_worker, daemon=True)
                t_setup.start()
                bg_threads.append(t_setup)

            if state["early_snap1"] is None:

                def delayed_snap_worker() -> None:
                    try:
                        if boot_stop.wait(10.0) or self.stop_event.is_set():
                            return
                        if deadline is not None and time.monotonic() >= deadline:
                            return
                        snap = self._capture_snapshot(
                            boot_dir / "early_snap1.txt",
                            expected_boot_id=boot_id,
                            reason="boot_plus_10s",
                            include_feature_md5=False,
                        )
                        if snap.get("rc") == 0:
                            state["early_snap1"] = snap
                    except Exception as exc:
                        self.record_event(
                            "delayed_snap_error", error=f"{type(exc).__name__}: {exc}"
                        )

                t_snap1 = threading.Thread(target=delayed_snap_worker, daemon=True)
                t_snap1.start()
                bg_threads.append(t_snap1)

            def watchdog_timer() -> None:
                while not boot_stop.is_set():
                    if self.stop_event.is_set() or (
                        deadline is not None and time.monotonic() >= deadline
                    ):
                        assert proc is not None
                        _terminate_and_reap(proc, grace=2.0)
                        return
                    boot_stop.wait(0.25)

            timer_thread = threading.Thread(target=watchdog_timer, daemon=True)
            timer_thread.start()

            assert proc.stdout is not None
            with (boot_dir / "running_log.log").open("ab") as log_fh:
                for raw_line in proc.stdout:
                    log_fh.write(raw_line)
                    log_fh.flush()
                    state["lines_seen"] = int(state["lines_seen"]) + 1
                    text = raw_line.decode("utf-8", "replace").rstrip("\r\n")
                    matched, pids, extra_svcs = match_watchdog_line(text)
                    if matched:
                        self.total_watchdog_triggers += 1
                        triggers.append(
                            {
                                "ts_utc": utc_now(),
                                "pids": pids,
                                "services": extra_svcs,
                                "line": text,
                            }
                        )
                        trigger_threads[:] = [t for t in trigger_threads if t.is_alive()]
                        now_m = time.monotonic()
                        has_new_pid = any(p not in recent_pids for p in pids)
                        if (now_m - last_trigger_mono >= 2.0) or has_new_pid:
                            if now_m - last_trigger_mono >= 2.0:
                                recent_pids.clear()
                            last_trigger_mono = now_m
                            recent_pids.update(pids)
                            launch_trigger_snap(text, pids, extra_svcs)
        finally:
            stream_elapsed = time.monotonic() - stream_t0
            boot_stop.set()
            if timer_thread is not None:
                timer_thread.join(timeout=3.0)
            if proc is not None:
                _terminate_and_reap(proc, grace=2.0)
                if proc.stdout is not None:
                    try:
                        proc.stdout.close()
                    except OSError:
                        pass
            if stderr_fh is not None:
                try:
                    stderr_fh.close()
                except OSError:
                    pass
            if self.stop_event.is_set() or (deadline is not None and time.monotonic() >= deadline):
                self._cancel_active_procs()
            for t in bg_threads:
                t.join(timeout=3.0)
            for t in trigger_threads:
                t.join(timeout=3.0)
            if any(t.is_alive() for t in bg_threads + trigger_threads):
                self._cancel_active_procs()
                for t in bg_threads + trigger_threads:
                    t.join(timeout=2.0)

        if uptime_s is not None:
            cur_u = state.get("_last_uptime_s")
            est_end = uptime_s + stream_elapsed
            state["_last_uptime_s"] = (
                max(float(cur_u), est_end) if isinstance(cur_u, (int, float)) else est_end
            )
        serializable = {k: v for k, v in state.items() if k != "boot_dir" and not k.startswith("_")}
        (boot_dir / "boot_summary.json").write_text(
            json.dumps(serializable, indent=2) + "\n", encoding="utf-8"
        )
        self.record_event(
            "boot_stream_ended",
            boot_index=state["boot_index"],
            boot_id=boot_id,
            triggers=len(triggers),
            lines_seen=state["lines_seen"],
            tail_rc=proc.returncode if proc is not None else None,
        )
        return stream_elapsed

    def run(self) -> dict[str, object]:
        self.bundle.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.bundle, 0o700)
        self.record_event(
            "watch_started",
            host=self.host,
            services=self.services,
            sync_time=self.do_sync_time,
            uart_port=self.uart_port,
            seconds=self.seconds,
        )
        if self.uart_port:
            self._uart_thread = threading.Thread(target=self._uart_reader, daemon=True)
            self._uart_thread.start()

        deadline = (time.monotonic() + self.seconds) if self.seconds is not None else None
        last_probe_err: str | None = None
        last_probe_err_mono = 0.0
        fast_exit_backoff = 1.0

        try:
            while not self.stop_event.is_set():
                if deadline is not None and time.monotonic() >= deadline:
                    break
                rc, out, err = run_ssh(
                    self.host,
                    self.ssh_config,
                    f"{REMOTE_ENV}cat /proc/sys/kernel/random/boot_id /proc/uptime",
                    timeout=5.0,
                    active_procs=self.active_procs,
                    procs_lock=self.procs_lock,
                )
                if rc != 0:
                    msg = err.strip()[:300] or f"ssh rc={rc}"
                    now_m = time.monotonic()
                    if msg != last_probe_err or now_m - last_probe_err_mono >= 30.0:
                        self.record_event("ssh_probe_error", rc=rc, error=msg)
                        last_probe_err = msg
                        last_probe_err_mono = now_m
                    self.stop_event.wait(1.0)
                    continue
                last_probe_err = None
                boot_id = parse_boot_id(out)
                uptime_s = parse_uptime(out)
                if not boot_id:
                    self.stop_event.wait(1.0)
                    continue
                elapsed = self._watch_one_boot(boot_id, uptime_s, deadline)
                if not self.stop_event.is_set() and (
                    deadline is None or time.monotonic() < deadline
                ):
                    if elapsed < 1.5:
                        self.stop_event.wait(fast_exit_backoff)
                        fast_exit_backoff = min(5.0, fast_exit_backoff * 2.0)
                    else:
                        fast_exit_backoff = 1.0
                        self.stop_event.wait(1.0)
        finally:
            self.stop_event.set()
            self._cancel_active_procs()
            if self._uart_thread is not None:
                self._uart_thread.join(timeout=3.0)

        outcome = (
            "recorded"
            if (self.boot_index > 0 or self.uart_bytes_captured > 0)
            else "no_boot_observed"
        )
        clean_boots = [
            {k: v for k, v in b.items() if k != "boot_dir" and not k.startswith("_")}
            for b in self.boot_summaries
        ]
        summary: dict[str, object] = {
            "outcome": outcome,
            "host": self.host,
            "bundle": str(self.bundle),
            "boots_observed": self.boot_index,
            "uart_bytes_captured": self.uart_bytes_captured,
            "watchdog_triggers_total": self.total_watchdog_triggers,
            "boots": clean_boots,
        }
        (self.bundle / "summary.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )
        self.record_event(
            "watch_finished",
            outcome=outcome,
            boots=self.boot_index,
            watchdog_triggers=self.total_watchdog_triggers,
        )
        return summary


def watch_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="oc bench watch",
        description=(
            "Continuous bench flight recorder: streams running_log across reboots, captures early-boot "
            "and pre-SIGKILL watchdog thread/PC/FD/IPC snapshots, and archives post-reboot saved_logs."
        ),
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_SSH_HOST,
        help=f"trusted SSH host alias (default: {DEFAULT_SSH_HOST})",
    )
    parser.add_argument(
        "--ssh-config",
        type=Path,
        default=None,
        help=f"SSH config path (defaults to {DEFAULT_SSH_CONFIG_REL} if present)",
    )
    parser.add_argument(
        "--bundle", type=Path, default=None, help="output directory for logs and forensics"
    )
    parser.add_argument(
        "--process",
        action="append",
        default=None,
        help=f"exact process name to snapshot (repeatable; default: {', '.join(DEFAULT_SERVICES)})",
    )
    parser.add_argument(
        "--seconds", type=float, default=None, help="optional finite run duration in seconds"
    )
    parser.add_argument(
        "--sync-time", action="store_true", help="sync RAM clock once per boot after SSH connects"
    )
    parser.add_argument(
        "--uart-port",
        default=None,
        help="optional read-only UART serial device to log alongside SSH",
    )
    parser.add_argument(
        "--owner", default=os.environ.get("HC_TERMINAL_ID") or f"oc-watch-{os.getpid()}"
    )
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)

    try:
        validate_host(args.host)
        services = validate_processes(args.process or list(DEFAULT_SERVICES))
    except ValueError as exc:
        parser.error(str(exc))
    if args.seconds is not None and not 1 <= args.seconds <= 86400:
        parser.error("--seconds must be between 1 and 86400")
    if args.ssh_config is not None and not args.ssh_config.is_file():
        parser.error(f"ssh config does not exist: {args.ssh_config}")
    ssh_cfg = resolve_default_ssh_config(args.ssh_config)

    if not args.live:
        print(
            json.dumps(
                {
                    "outcome": "dry_run_not_executed",
                    "opens_ssh": False,
                    "opens_uart": False,
                    "host": args.host,
                    "ssh_config": str(ssh_cfg) if ssh_cfg else None,
                    "services": services,
                    "sync_time": args.sync_time,
                    "uart_port": args.uart_port,
                    "seconds": args.seconds,
                }
            )
        )
        return 0

    if args.bundle is None:
        parser.error("--live requires --bundle")
    if args.bundle.exists():
        if not args.bundle.is_dir():
            parser.error(f"bundle path exists and is not a directory: {args.bundle}")
        if any(args.bundle.iterdir()):
            parser.error(f"bundle directory already exists and is non-empty: {args.bundle}")

    watcher = BenchWatcher(
        host=args.host,
        ssh_config=ssh_cfg,
        bundle=args.bundle,
        services=services,
        do_sync_time=args.sync_time,
        uart_port=args.uart_port,
        seconds=args.seconds,
        owner=args.owner,
    )

    def handle_sig(_signum: int, _frame: object) -> None:
        watcher.stop_event.set()

    prev_int = signal.signal(signal.SIGINT, handle_sig)
    prev_term = signal.signal(signal.SIGTERM, handle_sig)
    try:
        summary = watcher.run()
    finally:
        signal.signal(signal.SIGINT, prev_int)
        signal.signal(signal.SIGTERM, prev_term)

    print(json.dumps(summary))
    return 0 if summary["outcome"] == "recorded" else 1
