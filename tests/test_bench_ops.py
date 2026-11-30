"""Offline tests for oc bench acc, sync-time, and watch (watchdog flight recorder)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from open_connect import bench, ops

BOOT1 = "11111111-1111-1111-1111-111111111111"
BOOT2 = "22222222-2222-2222-2222-222222222222"


class FakeSerial:
    def __init__(
        self,
        port: str | None = None,
        baudrate: int = 9600,
        timeout: float = 1.0,
        write_timeout: float | None = None,
        exclusive: bool = False,
        **_kwargs: object,
    ) -> None:
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.write_timeout = write_timeout
        self.exclusive = exclusive
        self.dtr = True
        self.rts = True
        self.opened_with: tuple[bool, bool, str | None] | None = None
        self.closed = False
        self.writes: list[bytes] = []
        self.flushed = 0
        self.read_chunks: list[bytes] = []

    def open(self) -> None:
        self.opened_with = (self.dtr, self.rts, self.port)

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> FakeSerial:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def write(self, data: bytes) -> int:
        self.writes.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        self.flushed += 1

    def read(self, _n: int) -> bytes:
        if self.read_chunks:
            return self.read_chunks.pop(0)
        return b""


class BenchOpsTests(unittest.TestCase):
    def test_dry_runs_open_no_hardware_or_ssh(self) -> None:
        with (
            patch.object(ops, "send_relay_state") as relay,
            patch.object(ops.subprocess, "Popen") as spopen,
        ):
            for argv in (
                ["acc", "cycle"],
                ["sync-time", "--host", "cmu-bench"],
                ["watch", "--host", "cmu-bench", "--seconds", "10"],
            ):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = bench.main(argv)
                self.assertEqual(rc, 0)
                data = json.loads(buf.getvalue())
                self.assertEqual(data["outcome"], "dry_run_not_executed")
        relay.assert_not_called()
        spopen.assert_not_called()

    def test_input_validation_rejects_bad_hosts_processes_short_cycle_and_file_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg_file = Path(tmp) / "not-a-dir"
            reg_file.write_text("x", encoding="utf-8")
            missing_cfg = Path(tmp) / "missing.conf"
            bad_invocations = (
                ["acc", "cycle", "--off-seconds", "5"],
                ["acc", "cycle", "--off-seconds", "0"],
                ["sync-time", "--host", "-oProxyCommand=bad"],
                ["sync-time", "--ssh-config", str(missing_cfg)],
                ["watch", "--host", "$(bad)"],
                ["watch", "--process", "jci;rm"],
                ["watch", "--seconds", "0"],
                ["watch", "--ssh-config", str(missing_cfg)],
                ["watch", "--live", "--bundle", str(reg_file)],
            )
            for argv in bad_invocations:
                with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        bench.main(argv)
                    self.assertNotEqual(cm.exception.code, 0)

    def test_discover_relay_port_requires_unique_ch340(self) -> None:
        p1 = SimpleNamespace(device="/dev/cu.usbserial-210", vid=ops.RELAY_VID, pid=ops.RELAY_PID)
        p2 = SimpleNamespace(device="/dev/cu.usbserial-211", vid=ops.RELAY_VID, pid=ops.RELAY_PID)
        other = SimpleNamespace(device="/dev/cu.usbserial-A9048JM0", vid=0x0403, pid=0x6001)
        with patch("serial.tools.list_ports.comports", return_value=[other, p1]):
            self.assertEqual(ops.discover_relay_port(), "/dev/cu.usbserial-210")
        with patch("serial.tools.list_ports.comports", return_value=[other]):
            with self.assertRaises(RuntimeError):
                ops.discover_relay_port()
        with patch("serial.tools.list_ports.comports", return_value=[p1, p2]):
            with self.assertRaises(RuntimeError):
                ops.discover_relay_port()

    def test_acc_live_cycle_sends_off_waits_then_on_and_reports_partial_interruption(self) -> None:
        opened: list[FakeSerial] = []

        def fake_serial(port: str, baud: int, **kw: object) -> FakeSerial:
            inst = FakeSerial(port, baud, **kw)
            opened.append(inst)
            return inst

        sleeps: list[float] = []
        with (
            patch("serial.Serial", side_effect=fake_serial),
            patch.object(ops.time, "sleep", side_effect=sleeps.append),
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = bench.main(
                    ["acc", "cycle", "--port", "/dev/fake-relay", "--off-seconds", "20", "--live"]
                )
        self.assertEqual(rc, 0)
        res = json.loads(buf.getvalue())
        self.assertEqual(res["outcome"], "ok")
        self.assertEqual([s.writes for s in opened], [[ops.RELAY_OFF], [ops.RELAY_ON]])
        self.assertTrue(all(s.exclusive and s.write_timeout == 1 for s in opened))
        self.assertIn(20.0, sleeps)

        # Interruption after OFF must report acc_left_off=True and exit 2 (unknown)
        def interrupt_on_hold(secs: float) -> None:
            if secs >= 15.0:
                raise KeyboardInterrupt("user cancelled during hold")

        with (
            patch("serial.Serial", side_effect=fake_serial),
            patch.object(ops.time, "sleep", side_effect=interrupt_on_hold),
        ):
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = bench.main(
                    ["acc", "cycle", "--port", "/dev/fake-relay", "--off-seconds", "20", "--live"]
                )
        self.assertEqual(rc2, 2)
        res2 = json.loads(buf2.getvalue())
        self.assertEqual(res2["outcome"], "unknown")
        self.assertTrue(res2["acc_left_off"])
        self.assertEqual(res2["phase"], "after_off")

    def test_sync_time_live_verifies_ro_and_reports_before_after(self) -> None:
        captured: list[str] = []

        def fake_run_ssh(host: str, cfg: Path | None, cmd: str, **_kw: object):
            captured.append(cmd)
            return 0, "BEFORE=1970-01-01T00:00:40Z\nAFTER=2026-11-29T21:45:00Z\n", ""

        with patch.object(ops, "run_ssh", side_effect=fake_run_ssh):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = bench.main(["sync-time", "--host", "cmu-bench", "--live"])
        self.assertEqual(rc, 0)
        res = json.loads(buf.getvalue())
        self.assertEqual(res["outcome"], "synced")
        self.assertIn("date -u -s", captured[0])
        self.assertIn("/dev/ffx01p1", captured[0])
        self.assertIn("export PATH=", captured[0])

    def test_run_ssh_handles_non_utf8_bytes_without_crashing(self) -> None:
        with patch.object(
            ops,
            "build_ssh_command",
            return_value=[
                sys.executable,
                "-c",
                "import sys; sys.stdout.buffer.write(b'ok\\xff\\xfe\\n')",
            ],
        ):
            rc, out, err = ops.run_ssh("cmu-bench", None, "ignored", timeout=5.0)
        self.assertEqual(rc, 0)
        self.assertIn("ok", out)
        self.assertIn("\ufffd", out)
        self.assertEqual(err, "")

    def test_watchdog_line_matching_extracts_pids_and_15char_services(self) -> None:
        m1, pids1, svcs1 = ops.match_watchdog_line(
            "00:01:00.750 SM[267] Error (sm_heartbeat.cpp:926) Service [58] jciAAPA didn't respond in 30000 milliseconds"
        )
        self.assertTrue(m1)
        self.assertEqual(pids1, [])
        self.assertIn("L_jciAAPA", svcs1)

        m2, pids2, _ = ops.match_watchdog_line(
            "00:01:00.750 SM[267] Error: Service 58jciAAPA (pid: 2484) has not responded, killing its process"
        )
        self.assertTrue(m2)
        self.assertEqual(pids2, [2484])

        m3, pids3, svcs3 = ops.match_watchdog_line(
            '00:01:05.757 SM[267] Error (sm.cpp:1651 main) Process "jciAAPA" (2484) terminated due to signal 9 (SIGKILL)'
        )
        self.assertTrue(m3)
        self.assertEqual(pids3, [2484])
        self.assertIn("L_jciAAPA", svcs3)

        # Already L_-prefixed and >13-char service names stay bounded to 15 chars without L_L_
        m4, _, svcs4 = ops.match_watchdog_line(
            '00:01:05.757 SM[267] Error Process "L_veryLongServiceName" (999) terminated due to signal 9'
        )
        self.assertTrue(m4)
        self.assertEqual(svcs4, ["L_veryLongServi"])

        m5, pids5, svcs5 = ops.match_watchdog_line(
            "00:00:35.772 BDS[1234] Info Android Auto Wireless: Disconnected->Pass Thru"
        )
        self.assertFalse(m5)
        self.assertEqual(pids5, [])
        self.assertEqual(svcs5, [])

    def test_forensic_snapshot_script_is_valid_posix_sh(self) -> None:
        script = ops.forensic_snapshot_script(["L_jciAAPA", "aap_service"], extra_pids=[2484])
        check = subprocess.run(["/bin/sh", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(check.returncode, 0, check.stderr)
        # Target PIDs appear before slower FEATURE_MD5 / DMESG_TAIL sections
        self.assertLess(script.index("=== TARGET_PIDS ==="), script.index("=== FEATURE_MD5 ==="))

    def test_uart_reader_clears_rts_dtr_before_open_and_holds_adapter_lock(self) -> None:
        created: list[FakeSerial] = []
        lock_events: list[str] = []

        class StubLock:
            def __init__(self, **_kw: object) -> None:
                pass

            def __enter__(self) -> StubLock:
                lock_events.append("enter")
                return self

            def __exit__(self, *_: object) -> None:
                lock_events.append("exit")

        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "uart-watch"
            bundle.mkdir(mode=0o700)
            watcher = ops.BenchWatcher(
                host="cmu-bench",
                ssh_config=None,
                bundle=bundle,
                services=["L_jciAAPA"],
                uart_port="/dev/fake-uart",
            )

            def fake_serial(**kw: object) -> FakeSerial:
                s = FakeSerial(**kw)
                s.read_chunks = [b"boot log line\r\n"]

                def stop_after_read(n: int) -> bytes:
                    if s.read_chunks:
                        return s.read_chunks.pop(0)
                    watcher.stop_event.set()
                    return b""

                s.read = stop_after_read  # type: ignore[method-assign]
                created.append(s)
                return s

            with (
                patch.object(ops, "AdapterLock", StubLock),
                patch("serial.Serial", side_effect=fake_serial),
            ):
                watcher._uart_reader()

            self.assertEqual(lock_events, ["enter", "exit"])
            self.assertEqual(len(created), 1)
            self.assertEqual(created[0].opened_with, (False, False, "/dev/fake-uart"))
            self.assertTrue(created[0].exclusive)
            self.assertTrue(created[0].closed)
            self.assertEqual((bundle / "uart.log").read_bytes(), b"boot log line\r\n")

    def test_real_subprocess_reaping_and_stderr_file_redirect(self) -> None:
        """Exercise real child process lifecycle (SIGTERM -> SIGKILL escalation & stderr file)."""
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "reap-run"
            # Child ignores SIGTERM and prints to both stdout and stderr so we prove SIGKILL escalation + reaping
            stub_child = [
                sys.executable,
                "-u",
                "-c",
                (
                    "import signal, sys, time; "
                    "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                    "sys.stderr.write('ssh-warn-line\\n'); sys.stderr.flush(); "
                    "sys.stdout.write('00:00:30.000 alive\\n'); sys.stdout.flush(); "
                    "time.sleep(30)"
                ),
            ]
            boot_returned = {"done": False}

            def fake_run_ssh(host: str, cfg: Path | None, cmd: str, **_kw: object):
                if "boot_id /proc/uptime" in cmd:
                    if not boot_returned["done"]:
                        boot_returned["done"] = True
                        return 0, f"{BOOT1}\n34.00 4.00\n", ""
                    return 255, "", "down"
                if "===SAVED_OK===" in cmd:
                    return (
                        0,
                        "===SAVED_OK===\n===ERR_OK===\n10 /data_persist/log/error_logs/log\n",
                        "",
                    )
                return 0, f"=== BOOT_ID ===\n{BOOT1}\n=== UPTIME ===\n34.50 4.00\n", ""

            watcher = ops.BenchWatcher(
                host="cmu-bench",
                ssh_config=None,
                bundle=bundle,
                services=["L_jciAAPA"],
                seconds=1.2,
            )
            with (
                patch.object(ops, "run_ssh", side_effect=fake_run_ssh),
                patch.object(ops, "build_ssh_command", return_value=stub_child),
            ):
                summary = watcher.run()

            self.assertEqual(summary["outcome"], "recorded")
            b1 = bundle / f"boot-001-{BOOT1[:8]}"
            self.assertIn(b"00:00:30.000 alive", (b1 / "running_log.log").read_bytes())
            self.assertIn(b"ssh-warn-line", (b1 / "tail_ssh.stderr").read_bytes())

    def test_same_boot_reattach_resumes_tail_without_duplicate_sync_or_triggers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "reattach-run"
            probes = [
                f"{BOOT1}\n34.10 5.00\n",
                f"{BOOT1}\n45.00 6.00\n",
            ]
            probe_i = {"i": 0}
            tail_cmds: list[str] = []
            sync_calls = {"n": 0}

            def fake_run_ssh(host: str, cfg: Path | None, cmd: str, **_kw: object):
                if "boot_id /proc/uptime" in cmd:
                    if probe_i["i"] >= len(probes):
                        watcher.stop_event.set()
                        return 255, "", "done"
                    out = probes[probe_i["i"]]
                    probe_i["i"] += 1
                    return 0, out, ""
                if "===SAVED_OK===" in cmd:
                    return (
                        0,
                        "===SAVED_OK===\n===ERR_OK===\n10 /data_persist/log/error_logs/log\n",
                        "",
                    )
                if "date -u -s" in cmd:
                    sync_calls["n"] += 1
                    return 0, "BEFORE=1970-01-01T00:00:34Z\nAFTER=2026-11-29T22:00:00Z\n", ""
                return 0, f"=== BOOT_ID ===\n{BOOT1}\n=== UPTIME ===\n35.00 5.00\n", ""

            streams = [
                b"line1\n00:01:00.750 SM[267] Service 58jciAAPA (pid: 2484) has not responded, killing its process\n",
                b"line3 after reattach\n",
            ]
            pop_i = {"i": 0}

            def fake_popen(cmd: list[str], **_kw: object) -> MagicMock:
                tail_cmds.append(cmd[-1])
                p = MagicMock()
                p.stdout = io.BytesIO(streams[min(pop_i["i"], len(streams) - 1)])
                pop_i["i"] += 1
                p.poll.return_value = 0
                p.returncode = 0
                p.wait.return_value = 0
                return p

            watcher = ops.BenchWatcher(
                host="cmu-bench",
                ssh_config=None,
                bundle=bundle,
                services=["L_jciAAPA"],
                do_sync_time=True,
            )
            with (
                patch.object(ops, "run_ssh", side_effect=fake_run_ssh),
                patch.object(ops.subprocess, "Popen", side_effect=fake_popen),
            ):
                summary = watcher.run()

            # Same boot_id must remain 1 boot, 1 sync-time, 1 watchdog trigger, and resume at line 3
            self.assertEqual(summary["boots_observed"], 1)
            self.assertEqual(sync_calls["n"], 1)
            self.assertEqual(summary["watchdog_triggers_total"], 1)
            self.assertIn("tail -n +1 -f", tail_cmds[0])
            self.assertIn("tail -n +3 -f", tail_cmds[1])
            b1 = bundle / f"boot-001-{BOOT1[:8]}"
            self.assertEqual(len((b1 / "running_log.log").read_text().splitlines()), 3)

    def test_boot_id_collision_across_reboots_starts_new_boot_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "collision-run"
            # Sequence covering all Linux 3.0.35 cold-boot boot_id collision shapes:
            # 1) BOOT1 (uptime 34.10, +10 s streamed -> est_end 44.10)
            # 2) BOOT2 (uptime 33.50) - normal new boot
            # 3) BOOT1 (uptime 33.22, +10 s streamed -> est_end 43.22) - non-adjacent collision
            # 4) BOOT1 (uptime 38.00, +100 s wall clock) - consecutive collision below est_end (43.22)
            # 5) BOOT1 (uptime 55.00, +100 s wall clock) - consecutive collision above est_end via start jump
            # 6) BOOT2 (uptime=None initial probe) -> reattach with uptime 40.00 (backfills _boot_start_mono)
            #    -> consecutive collision with uptime 50.00 (+100 s wall clock) must start boot 7!
            probes = [
                (f"{BOOT1}\n34.10 5.00\n", 1000.0),
                (f"{BOOT2}\n33.50 5.00\n", 1100.0),
                (f"{BOOT1}\n33.22 5.00\n", 1200.0),
                (f"{BOOT1}\n38.00 5.00\n", 1300.0),
                (f"{BOOT1}\n55.00 5.00\n", 1400.0),
                (f"{BOOT2}\n", 1500.0),
                (f"{BOOT2}\n40.00 5.00\n", 1510.0),
                (f"{BOOT2}\n50.00 5.00\n", 1610.0),
            ]
            probe_i = {"i": 0}
            now_mono = {"t": 1000.0}
            tail_cmds: list[str] = []
            sync_calls = {"n": 0}

            def fake_run_ssh(host: str, cfg: Path | None, cmd: str, **_kw: object):
                if "boot_id /proc/uptime" in cmd:
                    if probe_i["i"] >= len(probes):
                        watcher.stop_event.set()
                        return 255, "", "done"
                    out, t_val = probes[probe_i["i"]]
                    now_mono["t"] = t_val
                    probe_i["i"] += 1
                    return 0, out, ""
                if "===SAVED_OK===" in cmd:
                    return (
                        0,
                        "===SAVED_OK===\n===ERR_OK===\n10 /data_persist/log/error_logs/log\n",
                        "",
                    )
                if "date -u -s" in cmd:
                    sync_calls["n"] += 1
                    return 0, "BEFORE=1970-01-01T00:00:34Z\nAFTER=2026-11-30T10:00:00Z\n", ""
                return 0, f"=== BOOT_ID ===\n{BOOT1}\n=== UPTIME ===\n35.00 5.00\n", ""

            def fake_popen(cmd: list[str], **_kw: object) -> MagicMock:
                tail_cmds.append(cmd[-1])

                def _stream_lines():
                    yield b"boot-line-1\n"
                    now_mono["t"] += 10.0
                    yield b"boot-line-2\n"

                p = MagicMock()
                p.stdout = _stream_lines()
                p.poll.return_value = 0
                p.returncode = 0
                p.wait.return_value = 0
                return p

            watcher = ops.BenchWatcher(
                host="cmu-bench",
                ssh_config=None,
                bundle=bundle,
                services=["L_jciAAPA"],
                do_sync_time=True,
            )
            with (
                patch.object(ops, "run_ssh", side_effect=fake_run_ssh),
                patch.object(ops.subprocess, "Popen", side_effect=fake_popen),
                patch.object(ops.time, "monotonic", side_effect=lambda: now_mono["t"]),
                patch.object(watcher.stop_event, "wait", return_value=False),
            ):
                summary = watcher.run()

            # Probes 1..5 are 5 distinct boots; probe 6 + probe 7 share boot 6 (reattach backfilling
            # _boot_start_mono after uptime_s=None); probe 8 jumps +100 s wall clock -> boot 7.
            self.assertEqual(summary["boots_observed"], 7)
            self.assertEqual(sync_calls["n"], 7)
            self.assertEqual(len(tail_cmds), 8)
            for idx in (0, 1, 2, 3, 4, 5, 7):
                self.assertIn("tail -n +1 -f", tail_cmds[idx])
            self.assertIn("tail -n +3 -f", tail_cmds[6])
            boots = summary["boots"]
            self.assertEqual([b["boot_index"] for b in boots], [1, 2, 3, 4, 5, 6, 7])
            self.assertNotIn("boot_id_collision", boots[0])
            self.assertNotIn("boot_id_collision", boots[1])
            for idx in (2, 3, 4, 5, 6):
                self.assertTrue(boots[idx].get("boot_id_collision"))
            self.assertEqual(boots[5]["reattach_count"], 1)
            self.assertEqual(boots[6]["reattach_count"], 0)
            for idx, bid in (
                (2, BOOT1),
                (3, BOOT1),
                (4, BOOT1),
                (6, BOOT2),
            ):
                bdir = bundle / f"boot-{idx + 1:03d}-{bid[:8]}"
                self.assertEqual(len((bdir / "running_log.log").read_text().splitlines()), 2)
                bjson = json.loads((bdir / "boot_summary.json").read_text())
                self.assertFalse(any(k.startswith("_") for k in bjson))
            # Verify on-disk summary.json also strips all private _-prefixed keys.
            disk_summary = json.loads((bundle / "summary.json").read_text())
            for b in disk_summary["boots"]:
                self.assertFalse(any(k.startswith("_") for k in b))
            events = [
                json.loads(line)
                for line in (bundle / "events.jsonl").read_text().splitlines()
                if line.strip()
            ]
            reattaches = [e for e in events if e["kind"] == "boot_reattach"]
            self.assertEqual([e["boot_index"] for e in reattaches], [6])
            collided_events = [
                e for e in events if e["kind"] == "boot_connected" and e.get("boot_id_collision")
            ]
            self.assertEqual([e["boot_index"] for e in collided_events], [3, 4, 5, 6, 7])

    def test_harvest_preserves_state_on_unavail_and_failed_delta_and_downloads_new_tarball(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "harvest-run"
            bundle.mkdir(mode=0o700)
            watcher = ops.BenchWatcher(
                host="cmu-bench", ssh_config=None, bundle=bundle, services=["L_jciAAPA"]
            )
            dest = bundle / "post"

            # 1. Initial baseline
            with patch.object(
                ops,
                "run_ssh",
                return_value=(
                    0,
                    "===SAVED_OK===\nlogs025.tar.bz2\n===ERR_OK===\n100 /data_persist/log/error_logs/log\n",
                    "",
                ),
            ):
                watcher._harvest_persistent_logs(dest)
            self.assertEqual(watcher.seen_saved_logs, {"logs025.tar.bz2"})
            self.assertEqual(watcher.last_error_log_lines, 100)

            # 2. Unmounted /data_persist must NOT wipe seen_saved_logs or reset last_error_log_lines
            with patch.object(
                ops, "run_ssh", return_value=(0, "===SAVED_UNAVAIL===\n===ERR_UNAVAIL===\n", "")
            ):
                watcher._harvest_persistent_logs(dest)
            self.assertEqual(watcher.seen_saved_logs, {"logs025.tar.bz2"})
            self.assertEqual(watcher.last_error_log_lines, 100)

            # 3. Failed delta fetch must NOT advance last_error_log_lines
            def fail_delta(_h: str, _c: Path | None, cmd: str, **_kw: object):
                if "===SAVED_OK===" in cmd:
                    return (
                        0,
                        "===SAVED_OK===\nlogs025.tar.bz2\n===ERR_OK===\n105 /data_persist/log/error_logs/log\n",
                        "",
                    )
                return 255, "", "ssh dropped"

            with patch.object(ops, "run_ssh", side_effect=fail_delta):
                watcher._harvest_persistent_logs(dest)
            self.assertEqual(watcher.last_error_log_lines, 100)

            # 4. Subsequent success downloads new tarball and advances last_error_log_lines
            def ok_delta(_h: str, _c: Path | None, cmd: str, **_kw: object):
                if "===SAVED_OK===" in cmd:
                    return (
                        0,
                        "===SAVED_OK===\nlogs025.tar.bz2\nlogs026.tar.bz2\n===ERR_OK===\n105 /data_persist/log/error_logs/log\n",
                        "",
                    )
                return 0, "new error line\n", ""

            with (
                patch.object(ops, "run_ssh", side_effect=ok_delta),
                patch.object(ops, "run_ssh_bytes", return_value=(0, b"BZh9tarball", b"")),
            ):
                res = watcher._harvest_persistent_logs(dest)
            self.assertEqual(res["archived_tarballs"], ["logs026.tar.bz2"])
            self.assertTrue(res["complete"])
            self.assertEqual(watcher.last_error_log_lines, 105)
            self.assertEqual((dest / "logs026.tar.bz2").read_bytes(), b"BZh9tarball")

    def test_harvest_cancellation_aborts_tarballs_and_skips_error_log_delta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "cancel-harvest"
            bundle.mkdir(mode=0o700)
            watcher = ops.BenchWatcher(
                host="cmu-bench", ssh_config=None, bundle=bundle, services=["L_jciAAPA"]
            )
            watcher.seen_saved_logs = {"logs025.tar.bz2"}
            watcher.last_error_log_lines = 100
            boot_stop = threading.Event()
            tarball_calls: list[str] = []
            delta_calls: list[str] = []

            def fake_run_ssh(_h: str, _c: Path | None, cmd: str, **_kw: object):
                if "===SAVED_OK===" in cmd:
                    return (
                        0,
                        "===SAVED_OK===\nlogs025.tar.bz2\nlogs026.tar.bz2\nlogs027.tar.bz2\n"
                        "===ERR_OK===\n110 /data_persist/log/error_logs/log\n",
                        "",
                    )
                delta_calls.append(cmd)
                return 0, "should not run\n", ""

            def fake_run_ssh_bytes(_h: str, _c: Path | None, cmd: str, **_kw: object):
                tarball_calls.append(cmd)
                # Cancel after first tarball finishes; second tarball and error_log delta must not run.
                boot_stop.set()
                return 0, b"BZh9first", b""

            with (
                patch.object(ops, "run_ssh", side_effect=fake_run_ssh),
                patch.object(ops, "run_ssh_bytes", side_effect=fake_run_ssh_bytes),
            ):
                res = watcher._harvest_persistent_logs(bundle / "post", boot_stop=boot_stop)

            self.assertEqual(len(tarball_calls), 1)
            self.assertIn("logs026.tar.bz2", tarball_calls[0])
            self.assertEqual(delta_calls, [])
            self.assertEqual(res["archived_tarballs"], ["logs026.tar.bz2"])
            self.assertFalse(res["complete"])
            self.assertTrue(res["cancelled"])
            self.assertEqual(watcher.seen_saved_logs, {"logs025.tar.bz2", "logs026.tar.bz2"})
            self.assertEqual(watcher.last_error_log_lines, 100)

    def test_reattach_retries_unavail_harvest_and_orders_sync_before_harvest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "retry-harvest"
            bundle.mkdir(mode=0o755)
            probes = [
                f"{BOOT1}\n34.10 5.00\n",
                f"{BOOT1}\n45.00 6.00\n",
            ]
            probe_i = {"i": 0}
            harvest_calls = {"n": 0}
            setup_order: list[str] = []
            harvest_done = threading.Event()

            def fake_run_ssh(_h: str, _c: Path | None, cmd: str, **_kw: object):
                if "boot_id /proc/uptime" in cmd:
                    if probe_i["i"] >= len(probes):
                        watcher.stop_event.set()
                        return 255, "", "done"
                    out = probes[probe_i["i"]]
                    probe_i["i"] += 1
                    return 0, out, ""
                if "date -u -s" in cmd:
                    setup_order.append("sync_time")
                    return 0, "BEFORE=1970-01-01T00:00:34Z\nAFTER=2026-11-29T22:00:00Z\n", ""
                if "=== BOOT_ID ===" in cmd:
                    setup_order.append("early_snap0")
                    return 0, f"=== BOOT_ID ===\n{BOOT1}\n=== UPTIME ===\n35.00 5.00\n", ""
                if "===SAVED_OK===" in cmd:
                    harvest_calls["n"] += 1
                    setup_order.append(f"harvest_{harvest_calls['n']}")
                    harvest_done.set()
                    if harvest_calls["n"] == 1:
                        return 0, "===SAVED_UNAVAIL===\n===ERR_UNAVAIL===\n", ""
                    return (
                        0,
                        "===SAVED_OK===\nlogs025.tar.bz2\n===ERR_OK===\n10 /data_persist/log/error_logs/log\n",
                        "",
                    )
                return 0, "", ""

            def fake_popen(_cmd: list[str], **_kw: object) -> MagicMock:
                harvest_done.clear()

                def _lines():
                    yield b"line\n"
                    harvest_done.wait(timeout=2.0)

                p = MagicMock()
                p.stdout = _lines()
                p.poll.return_value = 0
                p.returncode = 0
                p.wait.return_value = 0
                return p

            watcher = ops.BenchWatcher(
                host="cmu-bench",
                ssh_config=None,
                bundle=bundle,
                services=["L_jciAAPA"],
                do_sync_time=True,
            )
            with (
                patch.object(ops, "run_ssh", side_effect=fake_run_ssh),
                patch.object(ops.subprocess, "Popen", side_effect=fake_popen),
            ):
                summary = watcher.run()

            # Pre-existing 0o755 bundle directory must be tightened to 0o700
            self.assertEqual(os.stat(bundle).st_mode & 0o777, 0o700)
            self.assertEqual(summary["boots_observed"], 1)
            self.assertEqual(harvest_calls["n"], 2)
            # First attach must run sync_time -> early_snap0 -> harvest_1, then reattach retries harvest_2
            self.assertEqual(setup_order[:3], ["sync_time", "early_snap0", "harvest_1"])
            self.assertIn("harvest_2", setup_order)
            boot_summary = json.loads(
                (bundle / f"boot-001-{BOOT1[:8]}" / "boot_summary.json").read_text()
            )
            self.assertTrue(boot_summary["post_reboot_harvest"]["complete"])

    def test_watch_main_exits_nonzero_when_no_boot_observed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "empty-watch"
            with patch.object(ops, "run_ssh", return_value=(255, "", "Connection refused")):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = bench.main(
                        [
                            "watch",
                            "--host",
                            "cmu-bench",
                            "--bundle",
                            str(bundle),
                            "--seconds",
                            "1",
                            "--live",
                        ]
                    )
            self.assertEqual(rc, 1)
            summary = json.loads(buf.getvalue())
            self.assertEqual(summary["outcome"], "no_boot_observed")
            self.assertEqual(summary["boots_observed"], 0)
            self.assertIn("ssh_probe_error", (bundle / "events.jsonl").read_text())


if __name__ == "__main__":
    unittest.main()
