"""Unit tests for `oc bench mux` (Open Connect Bench USB Matrix & ACC controller CLI)."""

from __future__ import annotations

import contextlib
import io
import json
import unittest
from types import SimpleNamespace

from open_connect import bench, mux


class FakeSerial:
    def __init__(self, responses: list[bytes], short_write: bool = False) -> None:
        self._responses = list(responses)
        self._short_write = short_write
        self.writes: list[bytes] = []

    def __enter__(self) -> FakeSerial:
        return self

    def __exit__(self, *_exc) -> None:
        return None

    def reset_input_buffer(self) -> None:
        return None

    def write(self, data: bytes) -> int:
        self.writes.append(data)
        return len(data) - 1 if self._short_write else len(data)

    def flush(self) -> None:
        return None

    def readline(self) -> bytes:
        return self._responses.pop(0) if self._responses else b""


class BenchMuxTests(unittest.TestCase):
    def test_mux_dry_run_default(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = bench.main(["mux", "usb", "dev0", "--wait"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["outcome"], "dry_run_not_executed")
        self.assertEqual(out["command"], "USB 0")
        self.assertTrue(out["wait_usb_idle"])
        self.assertFalse(out["opens_port"])

    def test_mux_host_dry_run_and_atomic_usb_host(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = bench.main(["mux", "host", "mini", "--wait"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["outcome"], "dry_run_not_executed")
        self.assertEqual(out["command"], "HOST MINI")
        self.assertTrue(out["wait_usb_idle"])

        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            rc2 = bench.main(["mux", "usb", "dev1", "--host", "mini", "--wait"])
        self.assertEqual(rc2, 0)
        out2 = json.loads(buf2.getvalue())
        self.assertEqual(out2["command"], "USB 1 MINI")
        self.assertTrue(out2["wait_usb_idle"])

    def test_mux_post_subcommand_live_and_port_flags(self) -> None:
        fake = FakeSerial(
            [b'{"ok":true,"pong":true,"proto":2,"hw_rev":"2.0","fw":"bench-usb-mux-2.0"}\n']
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mux.mux_main(
                ["ping", "--port", "/dev/cu.usbserial-post", "--live"],
                serial_factory=lambda _p, timeout=1.5: fake,
            )
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["outcome"], "ok")
        self.assertEqual(out["port"], "/dev/cu.usbserial-post")
        self.assertEqual(fake.writes, [b"PING\n"])

    def test_mux_acc_cycle_guard_rejects_short_without_flag(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            mux.mux_main(["acc", "cycle", "--off-seconds", "5"])
        self.assertEqual(ctx.exception.code, 2)

    def test_mux_acc_cycle_allow_short_dry_run(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mux.mux_main(["acc", "cycle", "--off-seconds", "5", "--allow-short"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["command"], "ACC CYCLE 5")
        self.assertFalse(out["opens_port"])

    def test_mux_discover_ignores_non_mux_ch340(self) -> None:
        ports = [
            SimpleNamespace(device="/dev/cu.usbserial-lcus1", vid=0x1A86, pid=0x7523),
            SimpleNamespace(device="/dev/cu.usbserial-nano", vid=0x1A86, pid=0x7523),
        ]

        def factory(port: str, timeout: float = 1.5) -> FakeSerial:
            if port.endswith("lcus1"):
                return FakeSerial([b"\xff\xfe\x00"])  # binary noise / LCUS-1
            return FakeSerial(
                [b'{"ok":true,"pong":true,"proto":2,"hw_rev":"2.0","fw":"bench-usb-mux-2.0"}\n']
            )

        found = mux.discover_mux_port(ports_provider=lambda: ports, serial_factory=factory)
        self.assertEqual(found, "/dev/cu.usbserial-nano")

    def test_mux_live_usb_and_host_switch_with_wait(self) -> None:
        fake = FakeSerial(
            [
                b'{"ok":true,"proto":2,"host":"cmu","host_target":"mini","usb":"off","usb_target":"dev1","usb_busy":true,"kac":true,"acc":false}\n',
                b'{"ok":true,"proto":2,"host":"mini","host_target":"mini","usb":"dev1","usb_target":"dev1","usb_busy":false,"kac":true,"acc":false}\n',
            ]
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mux.mux_main(
                [
                    "usb",
                    "dev1",
                    "--host",
                    "mini",
                    "--wait",
                    "--port",
                    "/dev/cu.usbserial-test",
                    "--live",
                ],
                serial_factory=lambda _p, timeout=1.5: fake,
            )
        self.assertEqual(rc, 0)
        self.assertEqual(fake.writes, [b"USB 1 MINI\n", b"STATUS\n"])
        out = json.loads(buf.getvalue())
        self.assertEqual(out["outcome"], "ok")
        self.assertEqual(out["controller"]["usb"], "dev1")
        self.assertEqual(out["controller"]["host"], "mini")
        self.assertFalse(out["controller"]["usb_busy"])

    def test_mux_wait_rejects_divergent_target_channel_or_host(self) -> None:
        fake = FakeSerial(
            [
                b'{"ok":true,"proto":2,"host":"cmu","usb":"off","usb_target":"dev1","usb_busy":true}\n',
                b'{"ok":true,"proto":2,"host":"cmu","usb":"dev2","usb_target":"dev2","usb_busy":false}\n',
            ]
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mux.mux_main(
                ["usb", "dev1", "--wait", "--port", "/dev/cu.usbserial-test", "--live"],
                serial_factory=lambda _p, timeout=1.5: fake,
            )
        self.assertEqual(rc, 1)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["outcome"], "failed")
        self.assertIn("instead of expected 'dev1'", out["error"])

        fake_host = FakeSerial(
            [
                b'{"ok":true,"proto":2,"host":"cmu","host_target":"mini","usb":"dev1","usb_busy":true}\n',
                b'{"ok":true,"proto":2,"host":"cmu","host_target":"cmu","usb":"dev1","usb_busy":false}\n',
            ]
        )
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            rc2 = mux.mux_main(
                ["host", "mini", "--wait", "--port", "/dev/cu.usbserial-test", "--live"],
                serial_factory=lambda _p, timeout=1.5: fake_host,
            )
        self.assertEqual(rc2, 1)
        out2 = json.loads(buf2.getvalue())
        self.assertEqual(out2["outcome"], "failed")
        self.assertIn("USB host converged to 'cmu' instead of expected 'mini'", out2["error"])

    def test_mux_non_ascii_reply_raises_mux_error(self) -> None:
        fake = FakeSerial([b"\x80\xffgarbage\n"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mux.mux_main(
                ["status", "--port", "/dev/cu.usbserial-test", "--live"],
                serial_factory=lambda _p, timeout=1.5: fake,
            )
        self.assertEqual(rc, 1)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["outcome"], "failed")
        self.assertIn("MuxError: non-ASCII serial noise", out["error"])

    def test_mux_live_controller_error_returns_1(self) -> None:
        fake = FakeSerial([b'{"ok":false,"error":"unknown_command"}\n'])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mux.mux_main(
                ["--port", "/dev/cu.usbserial-test", "--live", "status"],
                serial_factory=lambda _p, timeout=1.5: fake,
            )
        self.assertEqual(rc, 1)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["outcome"], "failed")
        self.assertIn("unknown_command", out["error"])


if __name__ == "__main__":
    unittest.main()
