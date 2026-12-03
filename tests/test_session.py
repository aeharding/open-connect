import collections
import json
import os
import pty
import re
import select
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import open_connect.session as module
from open_connect.session import (
    AdapterLock,
    BenchError,
    Bundle,
    CommandDecoder,
    ProtocolError,
    Session,
    UnknownOutcome,
    prompt_state,
    resolve_adapter,
    verify_identity,
    wrap_command,
)

TOKEN = "a" * 32
ROOT = Path(__file__).resolve().parents[1]
IDENTITY_OUTPUT = (
    b"uid=0(cmu) gid=0(root)\nLinux cmu 3.0.35\n"
    b'JCI_SW_VER="MAZ_CMU-150_74.00.324"\nJCI_SW_VER_PATCH="A"\n'
    b'JCI_SW_FLAVOR="cmu150_NA"\n'
)


def response(token, output=b"ok\n", status=0, prompt=b"/tmp/root # "):
    return (
        b"\r\nCMU1 "
        + token.encode()
        + b" BEGIN\r\n"
        + output
        + b"\r\nCMU1 "
        + token.encode()
        + b" END "
        + str(status).encode()
        + b"\r\n"
        + prompt
    )


class FakeTransport:
    def __init__(self, chunks=(), callback=None, max_write=100000):
        self.chunks = collections.deque(chunks)
        self.callback = callback
        self.max_write = max_write
        self.tx = bytearray()
        self.pending = bytearray()

    def read(self, size):
        if self.chunks:
            chunk = self.chunks.popleft()
            if len(chunk) > size:
                self.chunks.appendleft(chunk[size:])
            return chunk[:size]
        time.sleep(0.001)
        return b""

    def write(self, data):
        data = data[: self.max_write]
        self.tx.extend(data)
        self.pending.extend(data)
        if self.pending.endswith(b"\r") and self.callback:
            pending = bytes(self.pending)
            self.pending.clear()
            self.chunks.extend(self.callback(pending))
        return len(data)


class MasterTransport:
    def __init__(self, fd):
        self.fd = fd

    def read(self, size):
        if select.select([self.fd], [], [], 0.01)[0]:
            return os.read(self.fd, size)
        return b""

    def write(self, data):
        return os.write(self.fd, data)


class SessionTests(unittest.TestCase):
    def setUp(self):
        # Fixture ports and child-process locks must not inherit a user's adapter.
        identity = patch.object(module, "IDENTITY", (0x0403, 0x6001, "A9048JM0"))
        environment = patch.dict(os.environ, {"OC_UART_SERIAL": "A9048JM0"})
        identity.start()
        environment.start()
        self.addCleanup(identity.stop)
        self.addCleanup(environment.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.bundle = Bundle(Path(self.tmp.name) / "bundle", "offline unittest", "test")

    def tearDown(self):
        self.bundle.finish("offline_test_finished")
        self.tmp.cleanup()

    def session(self, transport, timeout=0.1):
        return Session(transport, self.bundle, timeout=timeout)

    def test_fragmented_prompt_and_noise(self):
        t = FakeTransport([b"noise\x00\xff\r\n/tmp/", b"root # "])
        s = self.session(t)
        s.observe_prompt()
        self.assertEqual(s.state, "shell")
        self.assertEqual(t.tx, b"")

    def test_prompt_states_and_continuation_refusal_even_with_probe(self):
        for text, expected in (
            (b"cmu login: ", "login"),
            (b"Password: ", "password"),
            (b"\r\n> 0", "continuation"),
            (b"log # text", "unknown"),
        ):
            self.assertEqual(prompt_state(text), expected)
            if expected != "unknown":
                t = FakeTransport([text])
                with self.assertRaises(BenchError):
                    self.session(t).observe_prompt(solicit=True)
                self.assertEqual(t.tx, b"")

    def test_receive_only_binary_lossless_and_zero_tx(self):
        original = b"\x00\xffnoise\r\n/tmp/root # \x1b[0m"
        t = FakeTransport([original[:4], original[4:]])
        self.assertEqual(self.session(t).receive(0.02), original)
        self.assertEqual(t.tx, b"")
        self.assertEqual((self.bundle.path / "rx.bin").read_bytes(), original)
        events = [
            json.loads(line)
            for line in (self.bundle.path / "events.jsonl").read_text().splitlines()
        ]
        self.assertEqual(
            b"".join(bytes.fromhex(e["hex"]) for e in events if e.get("direction") == "rx"),
            original,
        )
        self.assertFalse(any(e.get("direction") == "tx" for e in events))

    def test_echo_fake_markers_ignored_and_fragmented_exit(self):
        wire = wrap_command("printf ok", TOKEN)
        self.assertNotIn(b"CMU1 " + TOKEN.encode() + b" BEGIN", wire)
        decoder = CommandDecoder(TOKEN)
        payload = (
            wire + b"\r\nlog CMU1 " + TOKEN.encode() + b" END 0\r\n" + response(TOKEN, status=7)
        )
        for byte in payload:
            decoder.feed(bytes([byte]))
        self.assertTrue(decoder.complete)
        self.assertEqual(decoder.exit_status, 7)
        self.assertIn(b"ok", decoder.output)

    def test_echo_only_never_completes(self):
        d = CommandDecoder(TOKEN)
        d.feed(wrap_command("true", TOKEN) + b"\r\n/tmp/root # ")
        self.assertFalse(d.complete)
        self.assertFalse(d.started)

    def test_duplicate_missing_and_partial_frames(self):
        begin = b"CMU1 " + TOKEN.encode() + b" BEGIN\n"
        end = b"CMU1 " + TOKEN.encode() + b" END 0\n"
        for payload in (begin + begin, end, begin + end + end):
            with self.assertRaises(ProtocolError):
                CommandDecoder(TOKEN).feed(payload)
        for payload in (begin + end[:-2], b"/tmp/root # ", begin + b"output\n"):
            d = CommandDecoder(TOKEN)
            d.feed(payload)
            self.assertFalse(d.complete)

    def test_timeout_after_tx_unknown_and_cannot_retry(self):
        t = FakeTransport()
        s = self.session(t, 0.02)
        s.state, s.identity = "shell", {"uid": 0}
        with self.assertRaises(UnknownOutcome):
            s.execute("printf x")
        before = bytes(t.tx)
        with self.assertRaises(UnknownOutcome):
            s.execute("printf y")
        with self.assertRaises(UnknownOutcome):
            s.observe_prompt(solicit=True)
        self.assertEqual(bytes(t.tx), before)
        self.assertEqual(s.state, "uncertain")
        self.assertEqual(self.bundle.meta["operations"][0]["outcome"], "unknown")

    def test_partial_writes_logged_and_real_status(self):
        def callback(wire):
            token = re.search(rb"' ([a-f0-9]{32}); sh -c", wire).group(1).decode()
            return [wire + response(token, status=9)]

        t = FakeTransport(callback=callback, max_write=7)
        s = self.session(t)
        s.state, s.identity = "shell", {"uid": 0}
        status, output = s.execute("exit 9")
        self.assertEqual(status, 9)
        self.assertEqual((self.bundle.path / "tx.bin").read_bytes(), bytes(t.tx))

    def test_identity_must_be_fresh_root_and_expected_firmware(self):
        self.assertEqual(verify_identity(IDENTITY_OUTPUT)["firmware"], "74.00.324A")
        self.assertEqual(verify_identity(IDENTITY_OUTPUT)["user"], "cmu")
        self.assertEqual(
            verify_identity(IDENTITY_OUTPUT.replace(b"uid=0(cmu)", b"uid=0(root)"))["user"],
            "root",
        )
        for bad in (
            IDENTITY_OUTPUT.replace(b"uid=0(cmu)", b"uid=1000(user)"),
            IDENTITY_OUTPUT + b'JCI_SW_VER_PATCH="A"\n',
            IDENTITY_OUTPUT.replace(b"74.00.324", b"74.00.325"),
            IDENTITY_OUTPUT.replace(b"74.00.324", b"55.00.750").replace(
                b'JCI_SW_VER_PATCH="A"', b'JCI_SW_VER_PATCH="B"'
            ),
        ):
            with self.assertRaises(ProtocolError):
                verify_identity(bad)
        s = self.session(FakeTransport())
        s.state = "shell"
        with self.assertRaises(BenchError):
            s.execute("true")

    def test_receive_and_observe_prompt_invalidate_stale_identity(self):
        t = FakeTransport(chunks=[b"login: "])
        s = self.session(t, timeout=0.05)
        s.state, s.identity = "shell", {"uid": 0}
        s.receive(0.02)
        self.assertEqual(s.state, "login")
        self.assertIsNone(s.identity)

        t2 = FakeTransport(chunks=[b"/tmp/root # "])
        s2 = self.session(t2, timeout=0.05)
        s2.state, s2.identity = "shell", {"uid": 0}
        s2.receive(0.02)
        self.assertEqual(s2.state, "shell")
        self.assertIsNone(s2.identity)
        with self.assertRaises(BenchError):
            s2.execute("true")

        t3 = FakeTransport(chunks=[b"/tmp/root # "])
        s3 = self.session(t3, timeout=0.05)
        s3.state, s3.identity = "shell", {"uid": 0}
        s3.observe_prompt()
        self.assertEqual(s3.state, "shell")
        self.assertIsNone(s3.identity)
        with self.assertRaises(BenchError):
            s3.execute("true")

    def test_empty_oc_workspace_falls_back_to_repo_root(self):
        with tempfile.TemporaryDirectory() as other_cwd:
            env = {
                **os.environ,
                "OC_WORKSPACE": "",
                "PYTHONPATH": str(ROOT / "tooling"),
            }
            child = subprocess.run(
                [sys.executable, "-c", "from open_connect.paths import ROOT; print(ROOT)"],
                cwd=other_cwd,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(Path(child.stdout.strip()), ROOT)

    def test_tx_bound_includes_quoting_overhead(self):
        with self.assertRaises(ValueError):
            wrap_command("x" * 600, TOKEN)
        with self.assertRaises(ValueError):
            wrap_command("'" * 150, TOKEN)

    def test_execute_invalid_command_records_no_operation(self):
        t = FakeTransport()
        s = self.session(t)
        s.state, s.identity = "shell", {"uid": 0}
        with self.assertRaises(ValueError):
            s.execute("x" * 600)
        self.assertEqual(self.bundle.meta["operations"], [])
        self.assertEqual(t.tx, b"")
        self.assertFalse(list(self.bundle.path.glob("*.command.txt")))

    def test_bundle_finish_closes_all_streams_on_fault_and_is_idempotent(self):
        b = Bundle(Path(self.tmp.name) / "fault-bundle", "fault test", "test")
        b.record("rx", b"abc")
        with patch.object(module.os, "fsync", side_effect=OSError("synthetic fsync failure")):
            with self.assertRaises(OSError):
                b.finish("completed")
        self.assertTrue(all(f.closed for f in b.streams.values()))
        self.assertFalse(b.closed)
        manifest = json.loads((b.path / "manifest.json").read_text())
        self.assertIn("synthetic fsync failure", manifest["error"])
        # Caller can cleanly escalate outcome after a failed finish; once sealed, repeat finish is a no-op.
        b.finish("unknown", "escalated after fsync failure")
        self.assertTrue(b.closed)
        self.assertEqual(
            json.loads((b.path / "manifest.json").read_text())["outcome"],
            "unknown",
        )
        b.finish("failed", "third call is a no-op")
        self.assertEqual(
            json.loads((b.path / "manifest.json").read_text())["outcome"],
            "unknown",
        )

    def test_descriptor_lock_contention_and_release(self):
        directory = Path(self.tmp.name) / "locks"
        with AdapterLock(directory) as first:
            fd = first.fd
            with self.assertRaises(BlockingIOError):
                with AdapterLock(directory):
                    self.fail("second owner acquired lock")
            self.assertIsNotNone(os.fstat(fd))
            inode = first.path.stat().st_ino
        with AdapterLock(directory) as later:
            self.assertEqual(later.path.stat().st_ino, inode)

    def test_lock_contention_other_process(self):
        directory = Path(self.tmp.name) / "locks"
        with AdapterLock(directory):
            code = (
                "from open_connect.session import AdapterLock; import sys; "
                "AdapterLock(sys.argv[1]).__enter__()"
            )
            child = subprocess.run(
                [sys.executable, "-B", "-c", code, str(directory)],
                cwd=ROOT,
                capture_output=True,
                timeout=3,
            )
        self.assertNotEqual(child.returncode, 0)
        self.assertIn(b"BlockingIOError", child.stderr)

    def test_production_identity_not_weakened_for_pty(self):
        def port(device="/dev/cu.usbserial-A9048JM0", serial="A9048JM0"):
            return SimpleNamespace(
                vid=0x0403, pid=0x6001, serial_number=serial, device=device, location="test"
            )

        self.assertEqual(resolve_adapter(lambda: [port()])["serial_number"], "A9048JM0")
        for ports in ([], [port(), port()], [port(serial="other")], [port(device="/dev/ttys999")]):
            with self.assertRaises(BenchError):
                resolve_adapter(lambda: ports)

    def test_explicit_adapter_serial_binds_resolution_and_lock(self):
        port = SimpleNamespace(
            vid=0x0403,
            pid=0x6001,
            serial_number="DEV123",
            device="/dev/cu.usbserial-DEV123",
            location="test",
        )
        directory = Path(self.tmp.name) / "locks"
        default_path = AdapterLock(directory).path
        with patch.object(module, "IDENTITY", (0x0403, 0x6001, "DEV123")):
            self.assertEqual(resolve_adapter(lambda: [port])["serial_number"], "DEV123")
            with AdapterLock(directory) as lock:
                self.assertNotEqual(lock.path, default_path)
                self.assertEqual(json.loads(lock.path.read_text())["identity"][2], "DEV123")
            for changes in (
                dict(vid=0x1A86),
                dict(serial_number="other"),
                dict(device="/dev/ttys999"),
            ):
                wrong = SimpleNamespace(**(vars(port) | changes))
                with self.assertRaises(BenchError):
                    resolve_adapter(lambda: [wrong])
            with self.assertRaises(BenchError):
                resolve_adapter(lambda: [port, port])
        for serial in ("", "../adapter", "bad\nserial", "x" * 65):
            with patch.object(module, "IDENTITY", (0x0403, 0x6001, serial)):
                with self.assertRaises(BenchError):
                    resolve_adapter(lambda: self.fail("invalid serial enumerated ports"))
                with self.assertRaises(BenchError):
                    AdapterLock(directory)
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os; from open_connect.session import IDENTITY, AdapterLock; "
                "os.environ['OC_UART_SERIAL']='CHANGED'; "
                "assert IDENTITY==(0x0403,0x6001,'DEV123'); print(IDENTITY[2])",
            ],
            env=dict(os.environ, OC_UART_SERIAL="DEV123"),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(child.stdout.strip(), "DEV123")

    def test_real_pty_shell_exit_and_identity(self):
        master, slave = pty.openpty()
        attrs = termios.tcgetattr(slave)
        attrs[3] &= ~termios.ECHO
        termios.tcsetattr(slave, termios.TCSANOW, attrs)
        env = dict(os.environ, PS1="/tmp/root # ", PS2="> ", ENV="")
        child = subprocess.Popen(
            ["/bin/sh", "-i"],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=env,
            start_new_session=True,
        )
        os.close(slave)
        try:
            s = self.session(MasterTransport(master), timeout=2)
            s.observe_prompt()
            s.identity = {"uid": 0, "source": "synthetic PTY only"}
            status, output = s.execute("printf 'hello\\n'; exit 17")
            self.assertEqual(status, 17)
            self.assertIn(b"hello", output)
            self.assertEqual(s.state, "shell")
        finally:
            child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)
            os.close(master)

    def test_pyserial35_receive_only_over_explicit_test_pty(self):
        import serial
        from open_connect.session import SETTINGS

        master, slave = pty.openpty()
        port = serial.Serial(port=None, **SETTINGS)
        try:
            port.dtr = False
            port.rts = False
            port.port = os.ttyname(slave)
            port.open()  # PTY injection lives in this test only.
            data = bytes([0, 255]) + b"synthetic\r\n"
            os.write(master, data)
            session = self.session(port)
            self.assertEqual(session.receive(0.08), data)
            self.assertFalse(select.select([master], [], [], 0.01)[0])
            self.assertEqual((self.bundle.path / "tx.bin").read_bytes(), b"")
        finally:
            port.close()
            os.close(master)
            os.close(slave)

    def test_cli_default_no_hardware_or_output_files(self):
        child = subprocess.run(
            [sys.executable, "-B", "-m", "open_connect", "uart"],
            capture_output=True,
            cwd=self.tmp.name,
            timeout=2,
        )
        self.assertEqual(child.returncode, 0, child.stderr)
        plan = json.loads(child.stdout)
        self.assertFalse(plan["opens_port"])
        self.assertFalse(plan["sends_bytes"])


class SessionDiagBodyTests(unittest.TestCase):
    """Focused unit tests for cmu/installer/session.sh --diag-body hardening."""

    SESSION_SH = ROOT / "cmu/installer/session.sh"

    def _make_tools(self, td: Path) -> Path:
        tools = td / "tools"
        tools.mkdir(mode=0o700, exist_ok=True)
        timeout_bin = tools / "timeout"
        timeout_bin.write_text(
            f"#!{sys.executable}\nimport os, sys\n"
            "a = sys.argv[1:]\n"
            "if len(a) >= 2 and a[0] == '-t':\n"
            "    a = a[2:]\n"
            "os.execvp(a[0], a)\n"
        )
        timeout_bin.chmod(0o700)
        return tools

    def _run_diag(
        self,
        td: Path,
        replacements: dict[str, str],
        reason: str = "periodic",
        extra_tools: Path | None = None,
    ) -> str:
        src = self.SESSION_SH.read_text()
        for old, new in replacements.items():
            self.assertIn(old, src, f"expected {old!r} in session.sh")
            src = src.replace(old, new)
        script = td / f"session-{reason}.sh"
        script.write_text(src)
        script.chmod(0o700)
        tools = extra_tools or self._make_tools(td)
        env = {**os.environ, "PATH": str(tools) + os.pathsep + os.environ.get("PATH", "")}
        res = subprocess.run(
            ["sh", str(script), "--diag-body", reason],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        return res.stdout

    def test_sysctl_single_read_cat_and_cpufreq_fields(self):
        src = self.SESSION_SH.read_text()
        self.assertIn('val=$(cat "$p" 2>/dev/null)', src)
        self.assertNotIn('read -r val < "$p"', src)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp).resolve()
            tools = self._make_tools(td)
            cat_log = td / "cat.log"
            cat_spy = tools / "cat"
            cat_spy.write_text(
                f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
                f"with Path({str(cat_log)!r}).open('a') as f:\n"
                "    f.write(' '.join(sys.argv[1:]) + '\\n')\n"
                "for p in sys.argv[1:]:\n"
                "    sys.stdout.buffer.write(Path(p).read_bytes())\n"
            )
            cat_spy.chmod(0o700)

            f_rmem = td / "tcp_rmem"
            f_rmem.write_text("4096\t262144\t1048576\n")
            f_wmem = td / "tcp_wmem"
            f_wmem.write_text("4096\t16384\t4194304\n")
            f_ssai = td / "tcp_slow_start_after_idle"
            f_ssai.write_text("0\n")
            f_dupack = td / "tcp_thin_dupack"
            f_dupack.write_text("1\n")
            f_lin = td / "tcp_thin_linear_timeouts"
            f_lin.write_text("1")
            f_nms = td / "tcp_no_metrics_save"
            f_nms.write_text("1\n")
            f_irq38 = td / "irq38_smp_affinity"
            f_irq38.write_text("2\n")
            f_irq44 = td / "irq44_smp_affinity"
            f_irq44.write_text("2\n")
            f_irq55 = td / "irq55_smp_affinity"
            f_irq55.write_text("2\n")
            f_txqlen = td / "wlan0_txqlen"
            f_txqlen.write_text("1000\n")
            f_ll = td / "tcp_low_latency"
            f_ll.write_text("1")
            f_khz = td / "scaling_cur_freq"
            f_khz.write_text("792000\n396000\n")
            f_gov = td / "scaling_governor"
            f_gov.write_text("")
            f_load = td / "loadavg"
            f_load.write_text("5.28 5.97 6.03 5/1327 1234\n")
            fake_proc = td / "proc"
            fake_proc.mkdir()

            out = self._run_diag(
                td,
                {
                    "/proc/loadavg": str(f_load),
                    "/proc/sys/net/ipv4/tcp_low_latency": str(f_ll),
                    "/proc/sys/net/ipv4/tcp_rmem": str(f_rmem),
                    "/proc/sys/net/ipv4/tcp_wmem": str(f_wmem),
                    "/proc/sys/net/ipv4/tcp_slow_start_after_idle": str(f_ssai),
                    "/proc/sys/net/ipv4/tcp_thin_dupack": str(f_dupack),
                    "/proc/sys/net/ipv4/tcp_thin_linear_timeouts": str(f_lin),
                    "/proc/sys/net/ipv4/tcp_no_metrics_save": str(f_nms),
                    "/proc/irq/38/smp_affinity": str(f_irq38),
                    "/proc/irq/44/smp_affinity": str(f_irq44),
                    "/proc/irq/55/smp_affinity": str(f_irq55),
                    "/sys/class/net/wlan0/tx_queue_len": str(f_txqlen),
                    "/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq": str(f_khz),
                    "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor": str(f_gov),
                    "/sys/class/thermal/thermal_zone0/temp": str(td / "missing_thermal"),
                    "/proc/[0-9]*": f"{fake_proc}/[0-9]*",
                    "/tmp/hostapd-wlan0.conf": str(td / "missing_hostapd"),
                    "/var/log/running_log/log": str(td / "missing_log"),
                    "/tmp/devmgr_debug.txt": str(td / "missing_devmgr"),
                    "/usr/sbin/iw": str(td / "missing_iw"),
                    "/usr/sbin/iptables": str(td / "missing_ipt"),
                    "/bin/busybox": str(td / "missing_bb"),
                },
                reason="periodic",
                extra_tools=tools,
            )
            self.assertIn("loadavg=5.28 5.97 6.03 5/1327 1234\n", out)
            self.assertIn("tcp_low_latency=1\n", out)
            self.assertIn("tcp_rmem=4096\t262144\t1048576\n", out)
            self.assertIn("tcp_wmem=4096\t16384\t4194304\n", out)
            self.assertIn("tcp_slow_start_after_idle=0\n", out)
            self.assertIn("tcp_thin_dupack=1\n", out)
            self.assertIn("tcp_thin_linear_timeouts=1\n", out)
            self.assertIn("tcp_no_metrics_save=1\n", out)
            self.assertIn("irq38_affinity=2\n", out)
            self.assertIn("irq44_affinity=2\n", out)
            self.assertIn("irq55_affinity=2\n", out)
            self.assertIn("wlan0_txqlen=1000\n", out)
            self.assertIn("cpu0_khz=792000\n", out)
            self.assertNotIn("396000", out)
            self.assertIn("cpu0_gov=<unavailable>\n", out)
            self.assertIn("thermal_c=<unavailable>\n", out)
            cat_calls = cat_log.read_text().splitlines()
            for expected_path in (
                f_rmem,
                f_wmem,
                f_ssai,
                f_dupack,
                f_lin,
                f_nms,
                f_irq38,
                f_irq44,
                f_irq55,
                f_txqlen,
                f_ll,
            ):
                self.assertIn(str(expected_path), cat_calls)

            # Missing new sysctl/net files fall back cleanly to <unavailable>.
            f_wmem.unlink()
            f_txqlen.unlink()
            out_missing = self._run_diag(
                td,
                {
                    "/proc/loadavg": str(f_load),
                    "/proc/sys/net/ipv4/tcp_wmem": str(f_wmem),
                    "/sys/class/net/wlan0/tx_queue_len": str(f_txqlen),
                    "/proc/[0-9]*": f"{fake_proc}/[0-9]*",
                    "/tmp/hostapd-wlan0.conf": str(td / "missing_hostapd"),
                    "/var/log/running_log/log": str(td / "missing_log"),
                    "/tmp/devmgr_debug.txt": str(td / "missing_devmgr"),
                    "/usr/sbin/iw": str(td / "missing_iw"),
                    "/usr/sbin/iptables": str(td / "missing_ipt"),
                    "/bin/busybox": str(td / "missing_bb"),
                },
                reason="periodic",
                extra_tools=tools,
            )
            self.assertIn("tcp_wmem=<unavailable>\n", out_missing)
            self.assertIn("wlan0_txqlen=<unavailable>\n", out_missing)

    def test_single_pass_proc_collection_all_daemons_dstate_wchan_and_top12(self):
        src = self.SESSION_SH.read_text()
        self.assertEqual(src.count("/proc/[0-9]*"), 1)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp).resolve()
            fake_proc = td / "proc"
            fake_proc.mkdir()

            daemons = [
                ("ipoddev_full_au", 3, "45000 kB", "8192 kB", 4),
                ("jci-linux_imx6_", 5, "90000 kB", "24000 kB", 0),
                ("bds", 7, "62000 kB", "11000 kB", 2),
                ("BdsMainThread", 1, "62000 kB", "11000 kB", None),
                ("L_jciBTHF", 2, "30000 kB", "5000 kB", 1),
                ("L_jciBTAUDIO", 2, "31000 kB", "5100 kB", 1),
                ("L_jciBTMUSIC", 2, "31000 kB", "5100 kB", 1),
                ("L_jcibteca", 2, "18000 kB", "4000 kB", 1),
                ("audio_manager", 4, "48000 kB", "7200 kB", 3),
                ("L_jciAudioPlaye", 4, "24000 kB", "6000 kB", 2),
                ("L_jciaudiosetti", 2, "14000 kB", "3200 kB", 1),
                ("L_jciRM", 3, "16000 kB", "3600 kB", 2),
                ("devicemanager", 6, "55000 kB", "9500 kB", 5),
                ("L_devicemanager", 6, "55000 kB", "9500 kB", 5),
                ("L_jcinavi", 4, "22000 kB", "5500 kB", 2),
                ("L_jcilvds_blm", 3, "19000 kB", "4200 kB", 2),
                ("L_jciCDRP", 2, "25000 kB", "4100 kB", 1),
                ("L_blm_nms_svc", 3, "29000 kB", "4800 kB", 2),
                ("L_NMS_svc", 3, "28000 kB", "4700 kB", 2),
                ("mdnsd", 1, "3200 kB", "800 kB", 3),
                ("mfid", 2, "4200 kB", "900 kB", 2),
                ("irq/378-wl12xx", 1, "0 kB", "0 kB", None),
                ("wl12xx_wq", 1, "0 kB", "0 kB", None),
                ("udhcpd", 1, "2400 kB", "600 kB", 2),
                ("syslog-ng", 2, "12000 kB", "2200 kB", 6),
                ("L_jciblmVdt", 3, "21000 kB", "4300 kB", 2),
                ("vim_app", 2, "19000 kB", "3800 kB", 1),
                ("natp", 2, "15000 kB", "2900 kB", 2),
                ("L_jciBLMSetting", 4, "27000 kB", "5200 kB", 3),
            ]
            for idx, (name, thr, vsz, rss, n_fds) in enumerate(daemons, start=100):
                pdir = fake_proc / str(idx)
                pdir.mkdir()
                (pdir / "comm").write_text(f"{name}\n")
                (pdir / "stat").write_text(
                    f"{idx} ({name}) S 1 1 1 0 -1 0 0 0 0 0 {idx} 10 0 0 20 0 {thr} 0 10\n"
                )
                (pdir / "status").write_text(
                    f"Name:\t{name}\nThreads:\t{thr}\nVmSize:\t  {vsz}\nVmRSS:\t  {rss}\n"
                )
                if n_fds is not None:
                    (pdir / "fd").mkdir()
                    for j in range(n_fds):
                        # Include a dangling symlink FD to verify -L counting matches /proc/pid/fd.
                        if j == 0 and n_fds == 4:
                            (pdir / "fd" / str(j)).symlink_to(td / "dangling-socket")
                        else:
                            (pdir / "fd" / str(j)).write_text("")

            # 17-char untracked name must NOT match --- procs --- (Linux TASK_COMM_LEN is 15).
            bad_comm = fake_proc / "199"
            bad_comm.mkdir()
            (bad_comm / "comm").write_text("ipoddev_full_auth\n")
            (bad_comm / "stat").write_text(
                "199 (ipoddev_full_auth) S 1 1 1 0 -1 0 0 0 0 0 1 1 0 0 20 0 1 0 10\n"
            )

            # High child-CPU spawner (low self utime+stime, huge cutime+cstime) must rank #1 in top_procs.
            spawner = fake_proc / "300"
            spawner.mkdir()
            (spawner / "comm").write_text("fork_spawner\n")
            (spawner / "stat").write_text(
                "300 (fork_spawner) S 1 1 1 0 -1 0 0 0 0 0 5 5 9000 1000 20 0 3 0 10\n"
            )

            # 26 D-state tasks with wchan -> verifies wchan output and exact 24-entry cap.
            for idx in range(26):
                pid = 500 + idx
                d_dir = fake_proc / str(pid)
                d_dir.mkdir()
                (d_dir / "comm").write_text(f"kworker/{idx}\n")
                (d_dir / "stat").write_text(
                    f"{pid} (kworker/{idx}) D 2 0 0 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 10\n"
                )
                (d_dir / "wchan").write_text(f"mmc_wait_{idx}\n")

            out = self._run_diag(
                td,
                {
                    "/proc/[0-9]*": f"{fake_proc}/[0-9]*",
                    "/var/log/running_log/log": str(td / "missing_log"),
                    "/tmp/devmgr_debug.txt": str(td / "missing_devmgr"),
                    "/usr/sbin/iw": str(td / "missing_iw"),
                    "/usr/sbin/iptables": str(td / "missing_ipt"),
                    "/bin/busybox": str(td / "missing_bb"),
                },
                reason="periodic",
            )

            # BusyBox 1.19.2 awk on Mazda v74 does not unescape backslash sequences in -F
            # (e.g. `-F '\t'` sets FS to literal "\t", breaking field splitting).
            script_src = (ROOT / "cmu/installer/session.sh").read_text(encoding="utf-8")
            self.assertNotRegex(script_src, r"awk\s+-F\s*['\"]?\\")

            procs_block = out.split("--- procs ---\n", 1)[1].split("--- d_state_procs ---", 1)[0]
            for name, thr, vsz, rss, n_fds in daemons:
                expected_frag = f"comm={name} "
                self.assertIn(expected_frag, procs_block)
                line = next(ln for ln in procs_block.splitlines() if expected_frag in ln)
                self.assertIn(f"threads={thr}", line)
                self.assertIn(f"vsize={vsz}", line)
                self.assertIn(f"rss={rss}", line)
                if n_fds is not None:
                    self.assertIn(f"fds={n_fds}", line)
                else:
                    self.assertNotIn("fds=", line)
            self.assertNotIn("ipoddev_full_auth", procs_block)

            dstate_block = out.split("--- d_state_procs ---\n", 1)[1].split("--- top_procs ---", 1)[
                0
            ]
            dstate_lines = [ln for ln in dstate_block.splitlines() if ln.startswith("pid=")]
            self.assertEqual(len(dstate_lines), 24)
            self.assertTrue(all("wchan=mmc_wait_" in ln for ln in dstate_lines))

            top_block = out.split("--- top_procs ---\n", 1)[1].split("\n===", 1)[0]
            top_lines = [ln for ln in top_block.splitlines() if ln.startswith("pid=")]
            self.assertEqual(len(top_lines), 12)
            self.assertEqual(
                top_lines[0],
                "pid=300 comm=fork_spawner nice=0 utime=5 stime=5 cutime=9000 cstime=1000 threads=3",
            )
            totals = []
            for ln in top_lines:
                m = re.search(r"utime=(\d+) stime=(\d+) cutime=(\d+) cstime=(\d+)", ln)
                self.assertIsNotNone(m, ln)
                assert m is not None
                totals.append(sum(int(g) for g in m.groups()))
            self.assertEqual(totals, sorted(totals, reverse=True))

    def test_syslog_caps_compact_stat_meminfo_df_dmesg_and_acc_off_fast_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp).resolve()
            tools = self._make_tools(td)
            fake_proc = td / "proc"
            fake_proc.mkdir()

            fake_stat = td / "stat"
            fake_stat.write_text(
                "cpu  100 0 50 900 0 1 2 0 0 0\n"
                "intr 424242" + (" 0" * 500) + "\n"
                "ctxt 99999\n"
                "btime 1700000000\n"
                "processes 12345\n"
                "procs_running 1\n"
                "procs_blocked 4\n"
                "softirq 7777 0 100 0 0 0 0 0 0 0 0\n"
            )
            fake_meminfo = td / "meminfo"
            fake_meminfo.write_text(
                "MemTotal: 782336 kB\n"
                "MemFree: 280000 kB\n"
                "Buffers: 10000 kB\n"
                "Cached: 150000 kB\n"
                "Active: 200000 kB\n"
                "Inactive: 100000 kB\n"
                "Dirty: 4 kB\n"
                "Writeback: 0 kB\n"
                "AnonPages: 230000 kB\n"
                "Shmem: 8192 kB\n"
                "Slab: 32000 kB\n"
                "SReclaimable: 12000 kB\n"
                "SUnreclaim: 20000 kB\n"
                "PageTables: 3400 kB\n"
                "VmallocTotal: 524288 kB\n"
            )
            fake_input = td / "input_devices"
            fake_input.write_text('N: Name="synaptics_ts"\nH: Handlers=event0\nP: Phys=i2c-0\n')
            fake_interrupts = td / "interrupts"
            fake_interrupts.write_text("           CPU0 CPU1\n 55: 100 0 GIC usdhc2\n")
            fake_devmgr_dbg = td / "devmgr_debug.txt"
            fake_devmgr_dbg.write_text("devmgr debug tail line\n")
            fake_arp = td / "arp"
            fake_arp.write_text(
                "IP address HW type Flags HW address Mask Device\n"
                "192.168.100.100 0x1 0x2 aa:bb:cc:dd:ee:ff * wlan0\n"
            )

            iw_marker = td / "iw.ran"
            ipt_marker = td / "ipt.ran"
            ping_marker = td / "ping.ran"
            fake_iw = tools / "fake-iw"
            fake_iw.write_text(
                f"#!{sys.executable}\nfrom pathlib import Path\n"
                f"Path({str(iw_marker)!r}).write_text('1')\n"
                "print('Interface wlan0\\n\\tchannel 6 (2437 MHz)')\n"
            )
            fake_iw.chmod(0o700)
            fake_ipt = tools / "fake-ipt"
            fake_ipt.write_text(
                f"#!{sys.executable}\nfrom pathlib import Path\n"
                f"Path({str(ipt_marker)!r}).write_text('1')\n"
                "print('Chain POSTROUTING')\n"
            )
            fake_ipt.chmod(0o700)
            fake_bb = tools / "fake-bb"
            fake_bb.write_text(
                f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
                "if len(sys.argv) > 1 and sys.argv[1] == 'ping':\n"
                f"    Path({str(ping_marker)!r}).write_text('1')\n"
                "    print('64 bytes from 192.168.100.100: time=5.0 ms')\n"
                "elif len(sys.argv) > 1 and sys.argv[1] == 'dmesg':\n"
                "    for i in range(1, 261):\n"
                "        print(f'[{i:6.2f}] kernel msg #{i:03d}')\n"
                "        if i % 4 == 0:\n"
                "            print(f'[{i:6.2f}] Attention: Writing register 0x1A internally.')\n"
                "        if i % 25 == 0:\n"
                "            print(f'[{i:6.2f}] GpioChip.c: Failed to find a pin named: Reverse')\n"
            )
            fake_bb.chmod(0o700)

            # Build a 300-event syslog plus benign/interleaved PlatformAudio and SCO boundary lines.
            log_lines = [f"CarPlay event #{i:03d}" for i in range(1, 296)]
            log_lines.extend(
                [
                    "00:36:50.245 UnrelatedApp DISCONNECT unrelated noise",
                    "00:36:50.246 Std[] Info (: ) 1970-01-01 12:32:27.867962 AM [PlatformAudio] ### CarPlayAudioConnectionStatus Notify Successr",
                    "00:46:00.227 AudioSvc HFP_SCO audio link opened",
                    "00:46:00.228 Std[] Info (: )  TUI reader thread: errno = 2822839 AM [PlatformAudio] ### CarPlayAudioConnectionStatus Notify Success",
                    "00:46:00.229 Std[] Info (: ) tuireader flush [PlatformAudio] ### CarPlayAudioConnectionStatus Notify Success",
                    "00:46:00.230 Std[] Info (: ) errno=5 [PlatformAudio] ### CarPlayAudioConnectionStatus Notify Success",
                    "00:46:00.231 Std[] Error (: ) [PlatformAudio] ### CarPlayAudioConnectionStatus Notify Success failed",
                ]
            )
            fake_log = td / "running.log"
            fake_log.write_text("\n".join(log_lines) + "\n")

            repl = {
                "/proc/[0-9]*": f"{fake_proc}/[0-9]*",
                "/proc/stat": str(fake_stat),
                "/proc/meminfo": str(fake_meminfo),
                "/proc/interrupts": str(fake_interrupts),
                "/proc/bus/input/devices": str(fake_input),
                "/proc/net/arp": str(fake_arp),
                "/tmp/devmgr_debug.txt": str(fake_devmgr_dbg),
                "/var/log/running_log/log": str(fake_log),
                "/usr/sbin/iw": str(fake_iw),
                "/usr/sbin/iptables": str(fake_ipt),
                "/bin/busybox": str(fake_bb),
            }

            out_per = self._run_diag(td, repl, reason="periodic", extra_tools=tools)
            self.assertIn("--- df ---\n", out_per)
            mem_out = out_per.split("--- meminfo ---\n", 1)[1].split("--- stat ---", 1)[0]
            for key in ("Shmem:", "Slab:", "SReclaimable:", "SUnreclaim:", "PageTables:"):
                self.assertIn(key, mem_out)
            self.assertNotIn("VmallocTotal:", mem_out)
            stat_out = out_per.split("--- stat ---\n", 1)[1].split("--- interrupts ---", 1)[0]
            self.assertIn("intr 424242\n", stat_out)
            self.assertNotIn("intr 424242 0", stat_out)
            self.assertIn("procs_blocked 4\n", stat_out)
            self.assertIn("softirq 7777", stat_out)
            self.assertIn("--- input_devices ---\n", out_per)
            self.assertIn('N: Name="synaptics_ts"\n', out_per)
            self.assertIn("=== WIRELESS ===\n", out_per)
            self.assertIn("--- devmgr_debug (non-ping tail) ---\n", out_per)
            self.assertTrue(iw_marker.exists() and ipt_marker.exists() and ping_marker.exists())

            dmesg_lines = (
                out_per.split("=== DMESG (tail) ===\n", 1)[1]
                .split("=== SYSTEM LOG (filtered) ===", 1)[0]
                .splitlines()
            )
            self.assertEqual(len(dmesg_lines), 200)
            self.assertIn("kernel msg #061", dmesg_lines[0])
            self.assertIn("kernel msg #260", dmesg_lines[-1])
            self.assertFalse(any("Writing register" in ln or "Reverse" in ln for ln in dmesg_lines))

            sys_per = out_per.split("=== SYSTEM LOG (filtered) ===\n", 1)[1].splitlines()
            self.assertEqual(len(sys_per), 220)
            # 295 numbered + 1 HFP_SCO + 4 preserved interleaved/error [PlatformAudio] = 300 kept -> newest 220 start at #081.
            self.assertEqual(sys_per[0], "CarPlay event #081")
            self.assertIn("HFP_SCO audio link opened", sys_per[-5])
            self.assertFalse(any("UnrelatedApp DISCONNECT" in ln for ln in sys_per))
            self.assertIn("TUI reader thread: errno = 2822839", sys_per[-4])
            self.assertIn("tuireader flush", sys_per[-3])
            self.assertIn("errno=5", sys_per[-2])
            self.assertIn("Notify Success failed", sys_per[-1])
            self.assertFalse(any("12:32:27.867962 AM [PlatformAudio]" in ln for ln in sys_per))

            # Fast-path acc_off skips interrupts, input_devices, WIRELESS (iw/iptables/ping),
            # devmgr_debug, and caps newest syslog to 150 lines.
            iw_marker.unlink()
            ipt_marker.unlink()
            ping_marker.unlink()
            out_acc = self._run_diag(td, repl, reason="acc_off", extra_tools=tools)
            self.assertFalse(iw_marker.exists())
            self.assertFalse(ipt_marker.exists())
            self.assertFalse(ping_marker.exists())
            for absent in (
                "--- interrupts ---",
                "--- input_devices ---",
                "=== WIRELESS ===",
                "--- devmgr_debug (non-ping tail) ---",
            ):
                self.assertNotIn(absent, out_acc)
            sys_acc = out_acc.split("=== SYSTEM LOG (filtered) ===\n", 1)[1].splitlines()
            self.assertEqual(len(sys_acc), 150)
            self.assertEqual(sys_acc[0], "CarPlay event #151")
            self.assertIn("Notify Success failed", sys_acc[-1])

    def test_hostapd_cfg_allowlist_symlink_refusal_and_acc_off_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp).resolve()
            fake_proc = td / "proc"
            fake_proc.mkdir()
            cfg = td / "hostapd-wlan0.conf"
            allowlisted = [
                "hw_mode=g",
                "channel=6",
                "beacon_int=100",
                "dtim_period=2",
                "ht_capab=[HT20][SHORT-GI-20]",
                "wmm_enabled=1",
                "ap_max_inactivity=300",
                "rts_threshold=2347",
                "fragm_threshold=2346",
            ]
            secrets_and_disallowed = [
                "interface=wlan0",
                "driver=nl80211",
                "ssid=MySecretCarAP",
                "wpa=2",
                "wpa_passphrase=TopSecretPassphrase99",
                "wpa_psk=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
                "wpa_key_mgmt=WPA-PSK",
                "ctrl_interface=/var/run/hostapd",
                "auth_algs=1",
                "ignore_broadcast_ssid=0",
                "radius_auth_secret=RadiusSecretValue",
                "# channel=11",
                "custom_channel=11",
                "channel_extra=11",
                "ht_capab=[HT20] password=LEAKED_PASS",
            ]
            cfg.write_text(
                "\n".join(secrets_and_disallowed[:5] + allowlisted + secrets_and_disallowed[5:])
                + "\n"
            )

            base_repl = {
                "/proc/[0-9]*": f"{fake_proc}/[0-9]*",
                "/var/log/running_log/log": str(td / "missing_log"),
                "/tmp/devmgr_debug.txt": str(td / "missing_devmgr"),
                "/usr/sbin/iw": str(td / "missing_iw"),
                "/usr/sbin/iptables": str(td / "missing_ipt"),
                "/bin/busybox": str(td / "missing_bb"),
            }

            # 1) Regular non-symlink file: emit only strictly allowlisted non-secret keys.
            out_reg = self._run_diag(
                td, {**base_repl, "/tmp/hostapd-wlan0.conf": str(cfg)}, reason="periodic"
            )
            self.assertIn("=== WIRELESS ===\n", out_reg)
            self.assertIn("--- hostapd_cfg ---\n", out_reg)
            cfg_block = out_reg.split("--- hostapd_cfg ---\n", 1)[1].split(
                "--- iptables_dscp ---", 1
            )[0]
            self.assertEqual(cfg_block.splitlines(), allowlisted)
            for secret_tok in (
                "MySecretCarAP",
                "TopSecretPassphrase99",
                "0123456789abcdef",
                "RadiusSecretValue",
                "LEAKED_PASS",
                "interface=",
                "ssid=",
                "wpa_passphrase=",
                "wpa_psk=",
                "ctrl_interface=",
                "# channel=11",
                "custom_channel=",
                "channel_extra=",
            ):
                self.assertNotIn(secret_tok, out_reg)

            # 2) Symlink must be refused completely (no header, no lines).
            sym = td / "hostapd-link.conf"
            sym.symlink_to(cfg)
            out_sym = self._run_diag(
                td, {**base_repl, "/tmp/hostapd-wlan0.conf": str(sym)}, reason="periodic"
            )
            self.assertNotIn("--- hostapd_cfg ---", out_sym)
            self.assertNotIn("hw_mode=g", out_sym)

            # 3) Missing file omits subsection cleanly.
            out_miss = self._run_diag(
                td,
                {**base_repl, "/tmp/hostapd-wlan0.conf": str(td / "absent-hostapd.conf")},
                reason="periodic",
            )
            self.assertNotIn("--- hostapd_cfg ---", out_miss)

            # 4) Fast-path acc_off skips WIRELESS including hostapd_cfg.
            out_acc = self._run_diag(
                td, {**base_repl, "/tmp/hostapd-wlan0.conf": str(cfg)}, reason="acc_off"
            )
            self.assertNotIn("=== WIRELESS ===", out_acc)
            self.assertNotIn("--- hostapd_cfg ---", out_acc)
            self.assertNotIn("hw_mode=g", out_acc)

            # 5) Output is bounded by head -n 20 even on a bloated config.
            cfg.write_text("\n".join(f"channel={i}" for i in range(1, 35)) + "\n")
            out_cap = self._run_diag(
                td, {**base_repl, "/tmp/hostapd-wlan0.conf": str(cfg)}, reason="periodic"
            )
            cap_block = out_cap.split("--- hostapd_cfg ---\n", 1)[1].split(
                "--- iptables_dscp ---", 1
            )[0]
            self.assertEqual(len(cap_block.splitlines()), 20)

    def test_syslog_audio_manager_filter_and_tau_spam_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp).resolve()
            fake_proc = td / "proc"
            fake_proc.mkdir()

            expected_audio = [
                "00:10:01.000 xse>AM> RouteChange src=CarPlay",
                "00:10:01.001 xse>AP> PolicyApply focus=main",
                "00:10:01.002 AM SourceSelect id=14",
                "00:10:01.003 AM VolumeStatus vol=22",
                "00:10:01.004 AM MuteStatus muted=0",
                "00:10:01.005 AM LastModeStatus mode=CP",
                "00:10:01.006 AM DipoCheckResult ok=1",
                "00:10:01.007 RM AudioResource acquired",
                "00:10:01.008 BLM HoldingAudio active",
                "00:10:01.009 BLM MainHighAudio granted",
                "00:10:01.010 Std[] Info (: ) [PlatformAudio] StreamRoute set=main",
                "00:10:01.010 Std[] Info (: ) 1970-01-01 12:32:27.867962 AM [PlatformAudio] ### CarPlayAudioPrepare - audioType=0",
                "00:10:01.010 Std[] Info (: ) 1970-01-01 12:32:27.867962 AM [PlatformAudio] ### CarPlayAudioStart called me->input=0, me->audioType=0",
                "00:10:01.010 Std[] Info (: ) 1970-01-01 12:32:32.006552 AM [PlatformAudio] ### CarPlayAudioStop called me->audioType=0",
                "00:10:01.011 xse>AM> Received TAU status:1",
                "00:10:01.012 xse>AM> Received TAU status:0x2",
            ]
            benign_spam = [
                "00:10:01.020 Std[] Info (: ) 1970-01-01 12:32:32.118740 AM [PlatformAudio] ### CarPlayAudioConnectionStatus Notify Successr",
                "00:10:01.022 xse>AM> SourceSelect DeviceName=PrivatePhoneName",
                "00:10:01.023 xse>AP> VolumeStatus VIN=JM1PRIVATE0000001",
            ]
            # 250 TAU status:0 spam lines trailing after the real audio events: without
            # explicit exclusion they would completely evict expected_audio from the
            # 150-line acc_off and 220-line periodic budgets.
            tau_spam = [f"00:10:02.{i:03d} xse>AM> Received TAU status:0" for i in range(200)] + [
                f"00:10:03.{i:03d} xse>AM> Received TAU status:0 ok" for i in range(50)
            ]
            fake_log = td / "running.log"
            fake_log.write_text("\n".join(expected_audio + benign_spam + tau_spam) + "\n")

            repl = {
                "/proc/[0-9]*": f"{fake_proc}/[0-9]*",
                "/tmp/hostapd-wlan0.conf": str(td / "missing_hostapd"),
                "/var/log/running_log/log": str(fake_log),
                "/tmp/devmgr_debug.txt": str(td / "missing_devmgr"),
                "/usr/sbin/iw": str(td / "missing_iw"),
                "/usr/sbin/iptables": str(td / "missing_ipt"),
                "/bin/busybox": str(td / "missing_bb"),
            }
            for reason in ("periodic", "acc_off"):
                with self.subTest(reason=reason):
                    out = self._run_diag(td, repl, reason=reason)
                    sys_lines = out.split("=== SYSTEM LOG (filtered) ===\n", 1)[1].splitlines()
                    self.assertEqual(sys_lines, expected_audio)
                    self.assertFalse(
                        any(
                            "Received TAU status:0" in ln and "status:0x" not in ln
                            for ln in sys_lines
                        )
                    )
                    self.assertFalse(
                        any("PrivatePhoneName" in ln or "JM1PRIVATE" in ln for ln in sys_lines)
                    )
                    self.assertFalse(
                        any("CarPlayAudioConnectionStatus Notify Success" in ln for ln in sys_lines)
                    )


if __name__ == "__main__":
    unittest.main()
