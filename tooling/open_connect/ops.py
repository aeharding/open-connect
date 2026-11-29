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
from datetime import datetime, timezone
from pathlib import Path

RELAY_ON = b"\xa0\x01\x01\xa2"
RELAY_OFF = b"\xa0\x01\x00\xa1"
RELAY_VID = 0x1A86
RELAY_PID = 0x7523

DEFAULT_SERVICES = ("L_jciAAPA", "aap_service", "bds", "L_jciBCA")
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
WATCHDOG_PID_RE = re.compile(r"(?:\bpid:\s*|\{Pid:|terminated due to signal \d+.*?\()([1-9][0-9]*)")
WATCHDOG_SVC_PID_RE = re.compile(r'Process "[^"]+" \(([1-9][0-9]*)\)')
WATCHDOG_SVC_NAME_RE = re.compile(
    r'(?:Service \[\d+\]\s+|\{Service:|Process ")([A-Za-z0-9_][A-Za-z0-9_.-]{0,31})'
)

RO_CHECK = (
    """awk '$1=="/dev/ffx01p1"&&$2=="/"&&$3=="relfs"{n++;m=$4}"""
    """END{exit !(n==1&&m=="ro,noatime")}' /proc/mounts || exit 70"""
)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def run_ssh(
    host: str, ssh_config: Path | None, remote_cmd: str, timeout: float = 10.0
) -> tuple[int, str, str]:
    cmd = build_ssh_command(host, ssh_config, remote_cmd)
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        out = (
            exc.stdout.decode("utf-8", "replace")
            if isinstance(exc.stdout, bytes)
            else (exc.stdout or "")
        )
        err = (
            exc.stderr.decode("utf-8", "replace")
            if isinstance(exc.stderr, bytes)
            else (exc.stderr or "")
        )
        return 124, out, err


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


def send_relay_state(port: str, on: bool) -> None:
    import serial

    with serial.Serial(port, 9600, timeout=1) as ser:
        ser.write(RELAY_ON if on else RELAY_OFF)
        ser.flush()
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

    try:
        port = args.port or discover_relay_port()
        if args.action == "on":
            send_relay_state(port, True)
        elif args.action == "off":
            send_relay_state(port, False)
        else:
            send_relay_state(port, False)
            time.sleep(args.off_seconds)
            send_relay_state(port, True)
    except (Exception, KeyboardInterrupt) as exc:
        print(
            json.dumps(
                {
                    "outcome": "failed",
                    "action": args.action,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
        )
        return 1

    print(
        json.dumps(
            {
                "outcome": "ok",
                "action": args.action,
                "port": port,
                "off_seconds": args.off_seconds if args.action == "cycle" else None,
                "timestamp_utc": utc_now(),
            }
        )
    )
    return 0


def sync_time_once(host: str, ssh_config: Path | None) -> dict:
    target_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    remote = (
        f"set -eu; {RO_CHECK}; "
        f'before=$(date -u "+%Y-%m-%dT%H:%M:%SZ"); '
        f"date -u -s {shlex.quote(target_utc)} >/dev/null; "
        f'after=$(date -u "+%Y-%m-%dT%H:%M:%SZ"); '
        f"{RO_CHECK}; "
        f'printf "BEFORE=%s\\nAFTER=%s\\n" "$before" "$after"'
    )
    rc, out, err = run_ssh(host, ssh_config, remote, timeout=10.0)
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
    parser.add_argument("--host", default="cmu-bench", help="trusted SSH host alias")
    parser.add_argument("--ssh-config", type=Path, default=None)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)

    try:
        validate_host(args.host)
    except ValueError as exc:
        parser.error(str(exc))

    if not args.live:
        print(
            json.dumps(
                {
                    "outcome": "dry_run_not_executed",
                    "opens_ssh": False,
                    "host": args.host,
                    "ssh_config": str(args.ssh_config) if args.ssh_config else None,
                    "modifies_flash": False,
                }
            )
        )
        return 0

    try:
        res = sync_time_once(args.host, args.ssh_config)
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
        for cand in (raw_name, f"L_{raw_name}"):
            if PROC_RE.fullmatch(cand) and cand not in svc_names:
                svc_names.append(cand)
    return True, pids, svc_names


def forensic_snapshot_script(services: list[str], extra_pids: list[int] | None = None) -> str:
    svc_list = " ".join(shlex.quote(s) for s in services)
    pid_list = " ".join(str(p) for p in (extra_pids or []) if p > 0)
    return (
        'echo "=== CAPTURE_UTC === $(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null)"\n'
        'echo "=== UPTIME ==="\n'
        "cat /proc/uptime 2>/dev/null\n"
        'echo "=== BOOT_ID ==="\n'
        "cat /proc/sys/kernel/random/boot_id 2>/dev/null\n"
        'echo "=== FEATURE_MD5 ==="\n'
        'for f in /tmp/open-connect/feature/*; do [ -f "$f" ] && [ ! -p "$f" ] && md5sum "$f"; done 2>/dev/null || true\n'
        'echo "=== IPCS_Q ==="\n'
        "ipcs -q 2>/dev/null || true\n"
        'echo "=== PROC_NET_TCP ==="\n'
        "cat /proc/net/tcp 2>/dev/null || true\n"
        'echo "=== MEMINFO ==="\n'
        "head -n 12 /proc/meminfo 2>/dev/null || true\n"
        f"pids={shlex.quote(pid_list)}\n"
        f"for name in {svc_list}; do\n"
        '  for p in $(pidof "$name" 2>/dev/null); do\n'
        '    case " $pids " in *" $p "*) ;; *) pids="$pids $p" ;; esac\n'
        "  done\n"
        "done\n"
        'echo "=== TARGET_PIDS === $pids"\n'
        "for pid in $pids; do\n"
        '  [ -d "/proc/$pid" ] || continue\n'
        '  pcomm=$(cat "/proc/$pid/comm" 2>/dev/null | tr "\\n" " ")\n'
        '  echo "=== PROCESS $pid ($pcomm) ==="\n'
        "  for t in /proc/$pid/task/*; do\n"
        '    [ -d "$t" ] || continue\n'
        '    tid=$(basename "$t")\n'
        '    comm=$(cat "$t/comm" 2>/dev/null | tr "\\n" " ")\n'
        '    wchan=$(cat "$t/wchan" 2>/dev/null | tr "\\n" " ")\n'
        '    statline=$(cat "$t/stat" 2>/dev/null)\n'
        '    vctx=$(grep -E "^(State|voluntary_ctxt_switches|nonvoluntary_ctxt_switches|SigPnd|ShdPnd|SigBlk):" '
        '"$t/status" 2>/dev/null | tr "\\n" ";")\n'
        '    echo "TID=$tid comm=[$comm] wchan=[$wchan] status=[$vctx]"\n'
        '    echo "  stat=$statline"\n'
        '    if [ -r "$t/stack" ]; then\n'
        '      echo "  stack:"\n'
        '      sed "s/^/    /" "$t/stack" 2>/dev/null | head -n 12\n'
        "    fi\n"
        "  done\n"
        '  echo "=== FDS $pid ==="\n'
        '  ls -la "/proc/$pid/fd" 2>/dev/null\n'
        '  echo "=== MAPS $pid ==="\n'
        '  cat "/proc/$pid/maps" 2>/dev/null\n'
        "done\n"
        'echo "=== DMESG_TAIL ==="\n'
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


class BenchWatcher:
    """Streams running_log across reboots, captures watchdog forensics, and archives saved_logs."""

    def __init__(
        self,
        host: str,
        ssh_config: Path | None,
        bundle: Path,
        services: list[str],
        do_sync_time: bool = False,
        uart_port: str | None = None,
        seconds: float | None = None,
    ) -> None:
        self.host = host
        self.ssh_config = ssh_config
        self.bundle = bundle
        self.services = services
        self.do_sync_time = do_sync_time
        self.uart_port = uart_port
        self.seconds = seconds
        self.stop_event = threading.Event()
        self.events_lock = threading.Lock()
        self.seen_saved_logs: set[str] | None = None
        self.last_error_log_lines: int | None = None
        self.boot_index = 0
        self.total_watchdog_triggers = 0
        self.boot_summaries: list[dict] = []
        self._uart_thread: threading.Thread | None = None

    def record_event(self, kind: str, **fields: object) -> None:
        entry = {"ts_utc": utc_now(), "kind": kind, **fields}
        line = json.dumps(entry, sort_keys=True) + "\n"
        with self.events_lock:
            with (self.bundle / "events.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(line)

    def _uart_reader(self) -> None:
        import serial

        uart_path = self.bundle / "uart.log"
        while not self.stop_event.is_set():
            ser = None
            try:
                ser = serial.Serial(
                    port=self.uart_port,
                    baudrate=115200,
                    bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    timeout=0.25,
                    rtscts=False,
                    dsrdtr=False,
                )
                ser.rts = False
                ser.dtr = False
                self.record_event("uart_opened", port=self.uart_port)
                with uart_path.open("ab") as fh:
                    while not self.stop_event.is_set():
                        chunk = ser.read(4096)
                        if chunk:
                            fh.write(chunk)
                            fh.flush()
            except Exception as exc:
                self.record_event(
                    "uart_error", port=self.uart_port, error=f"{type(exc).__name__}: {exc}"
                )
                self.stop_event.wait(2.0)
            finally:
                if ser is not None:
                    try:
                        ser.close()
                    except Exception:
                        pass

    def _capture_snapshot(
        self,
        out_path: Path,
        extra_pids: list[int] | None = None,
        extra_services: list[str] | None = None,
        reason: str = "",
    ) -> dict:
        svcs = list(self.services)
        for s in extra_services or []:
            if s not in svcs:
                svcs.append(s)
        script = forensic_snapshot_script(svcs, extra_pids)
        rc, out, err = run_ssh(self.host, self.ssh_config, script, timeout=12.0)
        out_path.write_text(out + (f"\n=== STDERR ===\n{err}" if err else ""), encoding="utf-8")
        info = {
            "path": str(out_path.relative_to(self.bundle)),
            "reason": reason,
            "rc": rc,
            "uptime_s": parse_uptime(out),
            "thread_700": "THREAD_700" in out,
            "extra_pids": extra_pids or [],
        }
        self.record_event("snapshot", **info)
        return info

    def _harvest_persistent_logs(self, dest_dir: Path) -> dict:
        dest_dir.mkdir(parents=True, exist_ok=True)
        rc, out, _ = run_ssh(
            self.host,
            self.ssh_config,
            "ls -1 /data_persist/log/saved_logs/ 2>/dev/null; echo '===ERR_WC==='; wc -l /data_persist/log/error_logs/log 2>/dev/null || echo 0",
            timeout=8.0,
        )
        if rc != 0:
            return {"archived_tarballs": [], "error_log_delta_lines": 0}

        files: list[str] = []
        err_lines = 0
        in_wc = False
        for line in out.splitlines():
            s = line.strip()
            if s == "===ERR_WC===":
                in_wc = True
                continue
            if in_wc:
                parts = s.split()
                if parts and parts[0].isdigit():
                    err_lines = int(parts[0])
            elif s.endswith(".tar.bz2") or s.endswith(".tar.gz"):
                files.append(s)

        archived: list[str] = []
        if self.seen_saved_logs is None:
            self.seen_saved_logs = set(files)
        else:
            new_files = [f for f in files if f not in self.seen_saved_logs]
            for name in new_files:
                if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
                    continue
                cmd = build_ssh_command(
                    self.host,
                    self.ssh_config,
                    f"cat /data_persist/log/saved_logs/{shlex.quote(name)}",
                )
                try:
                    proc = subprocess.run(
                        cmd,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        timeout=15.0,
                        check=False,
                    )
                    if proc.returncode == 0 and proc.stdout:
                        (dest_dir / name).write_bytes(proc.stdout)
                        archived.append(name)
                        self.seen_saved_logs.add(name)
                except subprocess.TimeoutExpired:
                    pass

        delta_lines = 0
        if self.last_error_log_lines is None:
            self.last_error_log_lines = err_lines
        else:
            if err_lines > self.last_error_log_lines:
                start = self.last_error_log_lines + 1
                rc_d, delta, _ = run_ssh(
                    self.host,
                    self.ssh_config,
                    f"sed -n '{start},{err_lines}p' /data_persist/log/error_logs/log 2>/dev/null",
                    timeout=8.0,
                )
                if rc_d == 0 and delta:
                    (dest_dir / "error_log_delta.txt").write_text(delta, encoding="utf-8")
                    delta_lines = len(delta.splitlines())
            elif err_lines < self.last_error_log_lines and err_lines > 0:
                rc_d, delta, _ = run_ssh(
                    self.host,
                    self.ssh_config,
                    "tail -n 200 /data_persist/log/error_logs/log 2>/dev/null",
                    timeout=8.0,
                )
                if rc_d == 0 and delta:
                    (dest_dir / "error_log_rotated_tail.txt").write_text(delta, encoding="utf-8")
                    delta_lines = len(delta.splitlines())
            self.last_error_log_lines = err_lines

        result = {"archived_tarballs": archived, "error_log_delta_lines": delta_lines}
        if archived or delta_lines:
            self.record_event("post_reboot_harvest", **result)
        return result

    def _watch_one_boot(self, boot_id: str, uptime_s: float | None, deadline: float | None) -> None:
        self.boot_index += 1
        boot_dir = self.bundle / f"boot-{self.boot_index:03d}-{boot_id[:8]}"
        boot_dir.mkdir(parents=True, exist_ok=True)
        self.record_event(
            "boot_connected", boot_index=self.boot_index, boot_id=boot_id, uptime_s=uptime_s
        )

        harvest = self._harvest_persistent_logs(boot_dir / "post_reboot")

        sync_info = None
        if self.do_sync_time:
            try:
                sync_info = sync_time_once(self.host, self.ssh_config)
                self.record_event("sync_time", **sync_info)
            except Exception as exc:
                self.record_event("sync_time_error", error=f"{type(exc).__name__}: {exc}")

        snap0 = self._capture_snapshot(boot_dir / "early_snap0.txt", reason="boot_connect")

        boot_stop = threading.Event()
        early_snap1: list[dict] = []

        def delayed_snap() -> None:
            if boot_stop.wait(10.0) or self.stop_event.is_set():
                return
            early_snap1.append(
                self._capture_snapshot(boot_dir / "early_snap1.txt", reason="boot_plus_10s")
            )

        snap_thread = threading.Thread(target=delayed_snap, daemon=True)
        snap_thread.start()

        triggers: list[dict] = []
        last_trigger_mono = 0.0
        recent_pids: set[int] = set()
        trigger_seq = 0
        trigger_threads: list[threading.Thread] = []

        def launch_trigger_snap(line_text: str, pids: list[int], extra_svcs: list[str]) -> None:
            nonlocal trigger_seq
            trigger_seq += 1
            seq = trigger_seq
            out_file = boot_dir / f"watchdog_snap_{seq:02d}.txt"
            self.record_event(
                "watchdog_trigger",
                boot_index=self.boot_index,
                seq=seq,
                pids=pids,
                services=extra_svcs,
                line=line_text,
            )
            t = threading.Thread(
                target=self._capture_snapshot,
                args=(out_file, pids, extra_svcs, f"watchdog_trigger_{seq}"),
                daemon=True,
            )
            t.start()
            trigger_threads.append(t)

        tail_cmd = build_ssh_command(
            self.host,
            self.ssh_config,
            "exec tail -n +1 -f /var/log/running_log/log 2>/dev/null",
            keepalive=True,
        )
        proc = subprocess.Popen(
            tail_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        def watchdog_timer() -> None:
            while not boot_stop.is_set():
                if self.stop_event.is_set() or (
                    deadline is not None and time.monotonic() >= deadline
                ):
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    return
                boot_stop.wait(0.25)

        timer_thread = threading.Thread(target=watchdog_timer, daemon=True)
        timer_thread.start()

        try:
            assert proc.stdout is not None
            with (boot_dir / "running_log.log").open("wb") as log_fh:
                for raw_line in proc.stdout:
                    log_fh.write(raw_line)
                    log_fh.flush()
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
                        now_m = time.monotonic()
                        has_new_pid = any(p not in recent_pids for p in pids)
                        if (now_m - last_trigger_mono >= 2.0) or has_new_pid:
                            if now_m - last_trigger_mono >= 2.0:
                                recent_pids.clear()
                            last_trigger_mono = now_m
                            recent_pids.update(pids)
                            launch_trigger_snap(text, pids, extra_svcs)
        finally:
            boot_stop.set()
            try:
                proc.terminate()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except OSError:
                    pass
            timer_thread.join(timeout=2.0)
            snap_thread.join(timeout=2.0)
            for t in trigger_threads:
                t.join(timeout=5.0)

        summary = {
            "boot_index": self.boot_index,
            "boot_id": boot_id,
            "first_uptime_s": uptime_s,
            "sync_time": sync_info,
            "early_snap0": snap0,
            "early_snap1": early_snap1[0] if early_snap1 else None,
            "post_reboot_harvest": harvest,
            "watchdog_triggers": triggers,
        }
        (boot_dir / "boot_summary.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )
        self.boot_summaries.append(summary)
        self.record_event(
            "boot_stream_ended", boot_index=self.boot_index, boot_id=boot_id, triggers=len(triggers)
        )

    def run(self) -> dict:
        self.bundle.mkdir(parents=True, exist_ok=True)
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
        last_boot_id: str | None = None

        while not self.stop_event.is_set():
            if deadline is not None and time.monotonic() >= deadline:
                break
            rc, out, _ = run_ssh(
                self.host,
                self.ssh_config,
                "cat /proc/sys/kernel/random/boot_id /proc/uptime 2>/dev/null",
                timeout=5.0,
            )
            if rc != 0:
                self.stop_event.wait(1.0)
                continue
            boot_id = parse_boot_id(out)
            uptime_s = parse_uptime(out)
            if not boot_id:
                self.stop_event.wait(1.0)
                continue
            if boot_id == last_boot_id and self.boot_index > 0:
                # Stream dropped transiently on same boot; reattach cleanly.
                self.record_event("boot_reattach", boot_id=boot_id, uptime_s=uptime_s)
            last_boot_id = boot_id
            self._watch_one_boot(boot_id, uptime_s, deadline)
            if not self.stop_event.is_set() and (deadline is None or time.monotonic() < deadline):
                self.stop_event.wait(1.0)

        self.stop_event.set()
        if self._uart_thread is not None:
            self._uart_thread.join(timeout=3.0)

        summary = {
            "outcome": "recorded",
            "host": self.host,
            "bundle": str(self.bundle),
            "boots_observed": self.boot_index,
            "watchdog_triggers_total": self.total_watchdog_triggers,
            "boots": self.boot_summaries,
        }
        (self.bundle / "summary.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )
        self.record_event(
            "watch_finished", boots=self.boot_index, watchdog_triggers=self.total_watchdog_triggers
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
    parser.add_argument("--host", default="cmu-bench", help="trusted SSH host alias")
    parser.add_argument("--ssh-config", type=Path, default=None)
    parser.add_argument(
        "--bundle", type=Path, default=None, help="output directory for logs and forensics"
    )
    parser.add_argument(
        "--process",
        action="append",
        default=None,
        help="exact process name to snapshot (repeatable; default: L_jciAAPA, aap_service, bds, L_jciBCA)",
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
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)

    try:
        validate_host(args.host)
        services = validate_processes(args.process or list(DEFAULT_SERVICES))
    except ValueError as exc:
        parser.error(str(exc))
    if args.seconds is not None and not 1 <= args.seconds <= 86400:
        parser.error("--seconds must be between 1 and 86400")

    if not args.live:
        print(
            json.dumps(
                {
                    "outcome": "dry_run_not_executed",
                    "opens_ssh": False,
                    "opens_uart": False,
                    "host": args.host,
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
    if args.bundle.exists() and any(args.bundle.iterdir()):
        parser.error(f"bundle directory already exists and is non-empty: {args.bundle}")

    watcher = BenchWatcher(
        host=args.host,
        ssh_config=args.ssh_config,
        bundle=args.bundle,
        services=services,
        do_sync_time=args.sync_time,
        uart_port=args.uart_port,
        seconds=args.seconds,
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
    return 0
