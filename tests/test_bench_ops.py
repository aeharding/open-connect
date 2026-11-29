"""Offline tests for oc bench acc, sync-time, and watch (watchdog flight recorder)."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from open_connect import bench, ops

BOOT1 = "11111111-1111-1111-1111-111111111111"
BOOT2 = "22222222-2222-2222-2222-222222222222"


class FakeSerial:
    def __init__(self, port: str, baudrate: int, timeout: float = 1.0) -> None:
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.writes: list[bytes] = []
        self.flushed = 0

    def __enter__(self) -> FakeSerial:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def write(self, data: bytes) -> int:
        self.writes.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        self.flushed += 1


class BenchOpsTests(unittest.TestCase):
    def test_dry_runs_open_no_hardware_or_ssh(self) -> None:
        with (
            patch.object(ops, "send_relay_state") as relay,
            patch.object(ops.subprocess, "run") as srun,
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
        srun.assert_not_called()
        spopen.assert_not_called()

    def test_input_validation_rejects_bad_hosts_processes_and_short_cycle(self) -> None:
        bad_invocations = (
            ["acc", "cycle", "--off-seconds", "5"],
            ["acc", "cycle", "--off-seconds", "0"],
            ["sync-time", "--host", "-oProxyCommand=bad"],
            ["watch", "--host", "$(bad)"],
            ["watch", "--process", "jci;rm"],
            ["watch", "--seconds", "0"],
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

    def test_acc_live_cycle_sends_off_waits_then_on(self) -> None:
        opened: list[FakeSerial] = []

        def fake_serial(port: str, baud: int, timeout: float = 1.0) -> FakeSerial:
            inst = FakeSerial(port, baud, timeout)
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
        self.assertEqual([s.flushed for s in opened], [1, 1])
        self.assertIn(20.0, sleeps)

    def test_sync_time_live_verifies_ro_and_reports_before_after(self) -> None:
        captured: list[str] = []

        def fake_run_ssh(host: str, cfg: Path | None, cmd: str, timeout: float = 10.0):
            captured.append(cmd)
            return 0, "BEFORE=1970-01-01T00:00:40Z\nAFTER=2026-11-29T21:45:00Z\n", ""

        with patch.object(ops, "run_ssh", side_effect=fake_run_ssh):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = bench.main(["sync-time", "--host", "cmu-bench", "--live"])
        self.assertEqual(rc, 0)
        res = json.loads(buf.getvalue())
        self.assertEqual(res["outcome"], "synced")
        self.assertEqual(res["cmu_before_utc"], "1970-01-01T00:00:40Z")
        self.assertEqual(res["cmu_after_utc"], "2026-11-29T21:45:00Z")
        self.assertIn("date -u -s", captured[0])
        self.assertIn("/dev/ffx01p1", captured[0])

    def test_watchdog_line_matching_extracts_pids_and_services(self) -> None:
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
            '00:01:05.757 SM[267] Error (sm.cpp:1651 main) Process "jciAAPA" (2484) terminated due to signal 9'
        )
        self.assertTrue(m3)
        self.assertEqual(pids3, [2484])
        self.assertIn("L_jciAAPA", svcs3)

        m4, pids4, svcs4 = ops.match_watchdog_line(
            "00:00:35.772 BDS[1234] Info Android Auto Wireless: Disconnected->Pass Thru"
        )
        self.assertFalse(m4)
        self.assertEqual(pids4, [])
        self.assertEqual(svcs4, [])

    def test_watcher_streams_triggers_watchdog_snap_and_harvests_post_reboot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "watch-run"
            boot_seq = [
                f"{BOOT1}\n34.10 5.00\n",
                f"{BOOT2}\n33.50 4.20\n",
            ]
            boot_idx = {"i": 0}
            snap_calls: list[str] = []

            def fake_run_ssh(host: str, cfg: Path | None, cmd: str, timeout: float = 10.0):
                if "boot_id /proc/uptime" in cmd:
                    if boot_idx["i"] >= len(boot_seq):
                        watcher.stop_event.set()
                        return 255, "", "closed"
                    out = boot_seq[boot_idx["i"]]
                    boot_idx["i"] += 1
                    return 0, out, ""
                if "===ERR_WC===" in cmd:
                    if boot_idx["i"] == 1:
                        return (
                            0,
                            "logs025_core264.tar.bz2\n===ERR_WC===\n100 /data_persist/log/error_logs/log\n",
                            "",
                        )
                    return (
                        0,
                        "logs025_core264.tar.bz2\nlogs026_core264_70-74.00.324A.tar.bz2\n===ERR_WC===\n102 /data_persist/log/error_logs/log\n",
                        "",
                    )
                if "sed -n '101,102p'" in cmd:
                    return 0, "line101 jciAAPA didn't respond\nline102 watchdog reboot\n", ""
                if "=== CAPTURE_UTC ===" in cmd:
                    snap_calls.append(cmd)
                    return (
                        0,
                        "=== UPTIME ===\n60.80 12.00\nTID=2484 comm=[L_jciAAPA] THREAD_700\n",
                        "",
                    )
                return 0, "", ""

            stream_outputs = [
                io.BytesIO(
                    b"00:00:30.000 normal boot line\n"
                    b"00:01:00.750 SM[267] Service [58] jciAAPA didn't respond in 30000 milliseconds\n"
                    b"00:01:00.750 SM[267] Service 58jciAAPA (pid: 2484) has not responded, killing its process\n"
                ),
                io.BytesIO(b"00:00:35.000 recovered boot line\n"),
            ]
            popen_idx = {"i": 0}

            def fake_popen(*_args: object, **_kwargs: object) -> MagicMock:
                p = MagicMock()
                p.stdout = stream_outputs[min(popen_idx["i"], len(stream_outputs) - 1)]
                popen_idx["i"] += 1
                p.wait.return_value = 0
                return p

            def fake_subproc_run(cmd: list[str], **_kwargs: object) -> MagicMock:
                res = MagicMock()
                res.returncode = 0
                res.stdout = b"BZh9fake-tarball-bytes"
                return res

            watcher = ops.BenchWatcher(
                host="cmu-bench",
                ssh_config=None,
                bundle=bundle,
                services=["L_jciAAPA", "aap_service"],
            )
            with (
                patch.object(ops, "run_ssh", side_effect=fake_run_ssh),
                patch.object(ops.subprocess, "Popen", side_effect=fake_popen),
                patch.object(ops.subprocess, "run", side_effect=fake_subproc_run),
            ):
                summary = watcher.run()

            self.assertEqual(summary["outcome"], "recorded")
            self.assertEqual(summary["boots_observed"], 2)
            self.assertEqual(summary["watchdog_triggers_total"], 2)

            b1 = bundle / f"boot-001-{BOOT1[:8]}"
            b2 = bundle / f"boot-002-{BOOT2[:8]}"
            self.assertTrue((b1 / "running_log.log").is_file())
            self.assertTrue((b1 / "early_snap0.txt").is_file())
            self.assertTrue((b1 / "watchdog_snap_01.txt").is_file())
            self.assertTrue((b1 / "watchdog_snap_02.txt").is_file())
            # Second trigger had new PID 2484 so it triggered a dedicated capture even inside 2s window
            self.assertTrue(any("2484" in c for c in snap_calls))
            # Boot 2 harvested the new saved_logs tarball and error_log delta
            self.assertEqual(
                (b2 / "post_reboot" / "logs026_core264_70-74.00.324A.tar.bz2").read_bytes(),
                b"BZh9fake-tarball-bytes",
            )
            self.assertIn(
                "watchdog reboot", (b2 / "post_reboot" / "error_log_delta.txt").read_text()
            )
            self.assertTrue((bundle / "events.jsonl").is_file())
            self.assertTrue((bundle / "summary.json").is_file())


if __name__ == "__main__":
    unittest.main()
