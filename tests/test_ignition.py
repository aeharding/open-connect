"""Offline host ASan+UBSan execution tests for cmu/installer/ignition.c."""

import errno
import fcntl
import os
import shutil
import signal
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.host_bins import host_ignition

BOOT_ID = "12345678-1234-1234-1234-123456789abc"
REV = "a" * 32
PKG = "b" * 64
BASE = "c" * 64
CUR = "d" * 64
AFTER = "e" * 64
SLEEP_MS = 80


def _make_record(phase="active", before="-", after="-", off="-", boot=BOOT_ID):
    return f"OC1|{phase}|{REV}|{PKG}|{BASE}|{CUR}|{before}|{after}|-|2|{off}|{boot}|-\n"


def _write_atomic(path: Path, text: str, mode: int = 0o600):
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}"
    tmp.write_text(text)
    tmp.chmod(mode)
    os.replace(tmp, path)


EV_SYN = 0
SYN_REPORT = 0
SYN_DROPPED = 3
EV_KEY = 1
KEY_BACKSPACE = 14
KEY_A = 30
KEY_NAV = 102
KEY_MUTE = 113


def _ev(typ: int, code: int, value: int) -> bytes:
    return struct.pack("<IIHHi", 0, 0, typ, code, value)


def _key(code: int, value: int) -> bytes:
    return _ev(EV_KEY, code, value) + _ev(EV_SYN, SYN_REPORT, 0)


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class IgnitionObserverTests(unittest.TestCase):
    def _setup_env(self, root: Path, *, phase="active", before="-", after="-"):
        ram = root / "tmp/open-connect"
        data = root / "tmp/mnt/data_persist/open-connect"
        gpio = root / "sys/class/gpio/ACC_Sense"
        dev_dir = root / "dev"
        ram.mkdir(parents=True, mode=0o700)
        data.mkdir(parents=True, mode=0o700)
        gpio.mkdir(parents=True, mode=0o755)
        dev_dir.mkdir(parents=True, mode=0o755)
        (dev_dir / "urandom").write_bytes(os.urandom(64))
        ram.chmod(0o700)
        data.chmod(0o700)
        (ram / "boot-id").symlink_to(BOOT_ID)
        (ram / "lock").touch(mode=0o600)
        (ram / "lock").chmod(0o600)
        rec = data / "record"
        _write_atomic(rec, _make_record(phase=phase, before=before, after=after), 0o600)
        acc = gpio / "value"
        _write_atomic(acc, "1\n", 0o644)
        env = {
            **os.environ,
            "OC_HOST_ROOT": str(root),
            "OC_HOST_NONROOT": "1",
            "OC_HOST_IGNITION_SLEEP_MS": str(SLEEP_MS),
        }
        return ram, data, acc, env

    def _wait_locked(self, lock_path: Path, proc: subprocess.Popen, timeout: float = 5.0):
        """Wait until the child holds an exclusive flock on ignition.lock."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                _, err = proc.communicate(timeout=1)
                self.fail(
                    f"ignition exited early ({proc.returncode}): {err.decode('utf-8', 'replace')}"
                )
            if lock_path.exists():
                with open(lock_path, "r+b") as lf:
                    try:
                        fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        return
                    else:
                        fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
            time.sleep(0.01)
        self.fail("ignition did not acquire ignition.lock before timeout")

    def _wait_off(self, rec_path: Path, expected: str, timeout: float = 3.0):
        deadline = time.monotonic() + timeout
        last = ""
        while time.monotonic() < deadline:
            if rec_path.exists():
                last = rec_path.read_text()
                fields = last.strip().split("|")
                if len(fields) == 13 and fields[10] == expected:
                    return fields
            time.sleep(0.01)
        self.fail(f"record field[10] did not reach {expected!r}; last={last!r}")

    def test_acc_bounce_sustained_off_quickstart_resume_and_boot_id_exit(self):
        ig = host_ignition()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram, data, acc, env = self._setup_env(root)
            rec = data / "record"
            proc = subprocess.Popen(
                [str(ig), BOOT_ID], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            )
            try:
                # Wait until observer holds ignition.lock and completes >=1 ACC=1 poll (seen_on=1).
                self._wait_locked(ram / "ignition.lock", proc)
                time.sleep(SLEEP_MS / 1000 * 2.5)
                self.assertEqual(rec.read_text().strip().split("|")[2], REV)
                # Brief ACC=0 bounce (<3 samples at 80 ms) must NOT rewrite the record or persist R_OFF.
                _write_atomic(acc, "0\n", 0o644)
                time.sleep(SLEEP_MS / 1000 * 0.7)
                _write_atomic(acc, "1\n", 0o644)
                time.sleep(SLEEP_MS / 1000 * 2.5)
                fields = rec.read_text().strip().split("|")
                self.assertEqual(
                    fields[2], REV, "bounce must not trigger any atomic record rewrite"
                )
                self.assertEqual(fields[10], "-")
                # Sustained ACC=0 (>=3 samples) persists R_OFF=BOOT_ID with fresh nonce.
                _write_atomic(acc, "0\n", 0o644)
                off_fields = self._wait_off(rec, BOOT_ID)
                self.assertNotEqual(off_fields[2], REV)
                self.assertEqual(rec.stat().st_mode & 0o777, 0o600)
                # QuickStart resume (ACC=1 in same kernel) clears R_OFF back to "-".
                _write_atomic(acc, "1\n", 0o644)
                self._wait_off(rec, "-")
                # Removing boot-id exits cleanly with code 0.
                (ram / "boot-id").unlink()
                _, err = proc.communicate(timeout=3)
                self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
            finally:
                try:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=3)
                finally:
                    for stream in (proc.stdout, proc.stderr):
                        if stream is not None:
                            stream.close()

    def test_single_instance_lock_and_ram_lock_contention_retry(self):
        ig = host_ignition()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram, data, acc, env = self._setup_env(root)
            rec = data / "record"
            proc = subprocess.Popen(
                [str(ig), BOOT_ID], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            )
            try:
                self._wait_locked(ram / "ignition.lock", proc)
                time.sleep(SLEEP_MS / 1000 * 2.5)
                # Second instance exits 0 immediately on EWOULDBLOCK.
                second = subprocess.run(
                    [str(ig), BOOT_ID], capture_output=True, text=True, timeout=3, env=env
                )
                self.assertEqual(second.returncode, 0, second.stderr)
                # Hold ram/lock while ACC drops to 0: observer must retry, not die!
                with open(ram / "lock", "r+b") as lf:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    _write_atomic(acc, "0\n", 0o644)
                    time.sleep(SLEEP_MS / 1000 * 5)
                    self.assertIsNone(proc.poll(), "observer died under ram/lock contention")
                    self.assertEqual(rec.read_text().strip().split("|")[10], "-")
                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
                self._wait_off(rec, BOOT_ID)
                (ram / "boot-id").unlink()
                _, err = proc.communicate(timeout=3)
                self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
            finally:
                try:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=3)
                finally:
                    for stream in (proc.stdout, proc.stderr):
                        if stream is not None:
                            stream.close()

    def test_survives_transient_pending_record_and_exits_on_removed(self):
        ig = host_ignition()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram, data, acc, env = self._setup_env(root, phase="set", before=CUR, after=AFTER)
            rec = data / "record"
            proc = subprocess.Popen(
                [str(ig), BOOT_ID], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            )
            try:
                self._wait_locked(ram / "ignition.lock", proc)
                time.sleep(SLEEP_MS / 1000 * 2.5)
                # ACC drops to 0 while record is transiently in "set" phase.
                _write_atomic(acc, "0\n", 0o644)
                time.sleep(SLEEP_MS / 1000 * 5)
                self.assertIsNone(proc.poll(), "observer permanently died on pending 'set' phase")
                self.assertEqual(rec.read_text().strip().split("|")[10], "-")
                # Once record settles back to "active", observer immediately persists R_OFF!
                _write_atomic(rec, _make_record(phase="active"), 0o600)
                self._wait_off(rec, BOOT_ID)
                # On uninstall ("removed"), next ACC transition exits non-zero cleanly.
                _write_atomic(rec, _make_record(phase="removed"), 0o600)
                _write_atomic(acc, "1\n", 0o644)
                _, err = proc.communicate(timeout=3)
                self.assertEqual(proc.returncode, 1, err.decode("utf-8", "replace"))
            finally:
                try:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=3)
                finally:
                    for stream in (proc.stdout, proc.stderr):
                        if stream is not None:
                            stream.close()

    def test_door_open_acc_zero_requires_acc_on_before_off_and_bad_gpio_exits(self):
        ig = host_ignition()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram, data, acc, env = self._setup_env(root)
            rec = data / "record"
            # Door-open boot: ACC_Sense starts at 0 and stays 0 across >=5 poll intervals.
            _write_atomic(acc, "0\n", 0o644)
            proc = subprocess.Popen(
                [str(ig), BOOT_ID], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            )
            try:
                self._wait_locked(ram / "ignition.lock", proc)
                time.sleep(SLEEP_MS / 1000 * 5.5)
                self.assertIsNone(proc.poll(), "observer exited during ACC=0 door-open idle")
                fields = rec.read_text().strip().split("|")
                self.assertEqual(fields[10], "-", "ACC=0 without prior ACC=1 must never set R_OFF")
                self.assertEqual(fields[2], REV, "ACC=0 idle must not rewrite record")
                # Once ignition turns ON (0 -> 1) and then sustains OFF (1 -> 0), R_OFF is persisted.
                _write_atomic(acc, "1\n", 0o644)
                time.sleep(SLEEP_MS / 1000 * 2.5)
                self.assertEqual(rec.read_text().strip().split("|")[10], "-")
                _write_atomic(acc, "0\n", 0o644)
                off_fields = self._wait_off(rec, BOOT_ID)
                self.assertNotEqual(off_fields[2], REV)
                (ram / "boot-id").unlink()
                _, err = proc.communicate(timeout=3)
                self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
            finally:
                try:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=3)
                finally:
                    for stream in (proc.stdout, proc.stderr):
                        if stream is not None:
                            stream.close()

        # Missing or corrupt ACC_Sense GPIO exits 1 cleanly without touching record[10].
        for case in ("missing", "corrupt"):
            with self.subTest(gpio=case), tempfile.TemporaryDirectory() as td:
                root = Path(td).resolve()
                _ram, data, acc, env = self._setup_env(root)
                rec = data / "record"
                if case == "missing":
                    acc.unlink()
                else:
                    _write_atomic(acc, "2\n", 0o644)
                res = subprocess.run(
                    [str(ig), BOOT_ID], capture_output=True, text=True, timeout=3, env=env
                )
                self.assertEqual(res.returncode, 1, res.stderr)
                fields = rec.read_text().strip().split("|")
                self.assertEqual(fields[10], "-")
                self.assertEqual(fields[2], REV)

    def _open_fifo_writer(self, fifo: Path, proc: subprocess.Popen, timeout: float = 3.0) -> int:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                _, err = proc.communicate(timeout=1)
                self.fail(
                    f"ignition exited early ({proc.returncode}): {err.decode('utf-8', 'replace')}"
                )
            try:
                return os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
            except OSError as exc:
                if exc.errno != errno.ENXIO:
                    raise
            time.sleep(0.01)
        self.fail("ignition did not open input FIFO before timeout")

    def _wait_fifo_closed(self, fifo: Path, proc: subprocess.Popen, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                _, err = proc.communicate(timeout=1)
                self.fail(
                    f"ignition exited early ({proc.returncode}): {err.decode('utf-8', 'replace')}"
                )
            try:
                fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
            except OSError as exc:
                if exc.errno == errno.ENXIO:
                    return
                raise
            else:
                os.close(fd)
            time.sleep(0.01)
        self.fail("ignition did not close input FIFO after disarm before timeout")

    def _wait_mark_req(self, path: Path, proc: subprocess.Popen, timeout: float = 3.0) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                _, err = proc.communicate(timeout=1)
                self.fail(
                    f"ignition exited early ({proc.returncode}): {err.decode('utf-8', 'replace')}"
                )
            if path.exists():
                text = path.read_text()
                if text.endswith("\n"):
                    return text
            time.sleep(0.01)
        self.fail("diag-mark.req was not created before timeout")

    def _cleanup_proc(self, proc: subprocess.Popen) -> None:
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
        finally:
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()

    def test_mark_unarmed_never_opens_input_and_rejects_bad_armed_files(self):
        ig = host_ignition()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram, data, acc, env = self._setup_env(root)
            fifo = root / "mark.fifo"
            os.mkfifo(fifo)
            env["OC_HOST_MARK_INPUT"] = str(fifo)
            env["OC_HOST_MARK_HOLD_MS"] = "150"
            env["OC_HOST_MARK_COOLDOWN_MS"] = "200"
            proc = subprocess.Popen(
                [str(ig), BOOT_ID], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            )
            try:
                self._wait_locked(ram / "ignition.lock", proc)
                # 1) diag-armed absent -> never opens FIFO.
                time.sleep(SLEEP_MS / 1000 * 3)
                with self.assertRaises(OSError) as ctx:
                    os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                self.assertEqual(ctx.exception.errno, errno.ENXIO)

                # 2) diag-armed wrong mode (0644) -> refused, never opens FIFO.
                armed = ram / "diag-armed"
                armed.write_text("")
                armed.chmod(0o644)
                time.sleep(SLEEP_MS / 1000 * 3)
                with self.assertRaises(OSError) as ctx:
                    os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                self.assertEqual(ctx.exception.errno, errno.ENXIO)
                armed.unlink()

                # 3) diag-armed symlink to a 0600 file -> refused, never opens FIFO.
                target = root / "armed-target"
                target.write_text("")
                target.chmod(0o600)
                armed.symlink_to(target)
                time.sleep(SLEEP_MS / 1000 * 3)
                with self.assertRaises(OSError) as ctx:
                    os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                self.assertEqual(ctx.exception.errno, errno.ENXIO)
                armed.unlink()

                # ACC polling continues unaffected while unarmed.
                _write_atomic(acc, "0\n", 0o644)
                self._wait_off(data / "record", BOOT_ID)
                (ram / "boot-id").unlink()
                _, err = proc.communicate(timeout=3)
                self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
            finally:
                self._cleanup_proc(proc)

    def test_mark_short_hold_valid_hold_autorepeat_and_single_fire(self):
        ig = host_ignition()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram, _data, _acc, env = self._setup_env(root)
            fifo = root / "mark.fifo"
            os.mkfifo(fifo)
            armed = ram / "diag-armed"
            armed.write_text("")
            armed.chmod(0o600)
            req = ram / "diag-mark.req"
            env["OC_HOST_MARK_INPUT"] = str(fifo)
            env["OC_HOST_MARK_HOLD_MS"] = "220"
            env["OC_HOST_MARK_COOLDOWN_MS"] = "300"
            proc = subprocess.Popen(
                [str(ig), BOOT_ID], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            )
            wfd = -1
            try:
                self._wait_locked(ram / "ignition.lock", proc)
                wfd = self._open_fifo_writer(fifo, proc)

                # Short hold (< hold_ms) must NOT trigger.
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                time.sleep(0.05)
                os.write(wfd, _key(KEY_BACKSPACE, 0))
                time.sleep(0.32)
                self.assertFalse(req.exists(), "short Back hold must not write diag-mark.req")

                # Full solo hold with kernel autorepeat (value=2) bursts triggers ONCE.
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                for _ in range(4):
                    time.sleep(0.03)
                    os.write(wfd, _key(KEY_BACKSPACE, 2))
                content = self._wait_mark_req(req, proc)
                st = req.lstat()
                self.assertFalse(req.is_symlink())
                self.assertEqual(st.st_mode & 0o777, 0o600)
                self.assertTrue(content.strip().isdigit(), content)

                # Continuing to hold past cooldown + hold_ms (with autorepeat and duplicate
                # value=1) MUST NOT re-trigger until physical key release.
                req.unlink()
                for _ in range(6):
                    time.sleep(0.06)
                    os.write(wfd, _key(KEY_BACKSPACE, 2))
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                time.sleep(0.30)
                self.assertFalse(
                    req.exists(), "single physical hold must fire at most once even past cooldown"
                )
                os.write(wfd, _key(KEY_BACKSPACE, 0))

                (ram / "boot-id").unlink()
                _, err = proc.communicate(timeout=3)
                self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
            finally:
                if wfd >= 0:
                    os.close(wfd)
                self._cleanup_proc(proc)

    def test_mark_concurrent_key_abort_preheld_key_and_syn_dropped(self):
        ig = host_ignition()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram, _data, _acc, env = self._setup_env(root)
            fifo = root / "mark.fifo"
            os.mkfifo(fifo)
            armed = ram / "diag-armed"
            armed.write_text("")
            armed.chmod(0o600)
            req = ram / "diag-mark.req"
            env["OC_HOST_MARK_INPUT"] = str(fifo)
            env["OC_HOST_MARK_HOLD_MS"] = "220"
            env["OC_HOST_MARK_COOLDOWN_MS"] = "100"
            proc = subprocess.Popen(
                [str(ig), BOOT_ID], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            )
            wfd = -1
            try:
                self._wait_locked(ram / "ignition.lock", proc)
                wfd = self._open_fifo_writer(fifo, proc)

                # 1) Back + Nav + Mute concurrent press immediately aborts hold.
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                time.sleep(0.05)
                os.write(wfd, _key(KEY_NAV, 1) + _key(KEY_MUTE, 1))
                time.sleep(0.32)
                self.assertFalse(req.exists(), "Back+Nav+Mute must abort hold")
                # Releasing Nav+Mute while Back remains held must NOT resurrect hold.
                os.write(wfd, _key(KEY_MUTE, 0) + _key(KEY_NAV, 0))
                time.sleep(0.32)
                self.assertFalse(req.exists(), "releasing combo keys must not resurrect hold")
                os.write(wfd, _key(KEY_BACKSPACE, 0))

                # 2) Pre-held other key (Nav down -> Back down) is ignored.
                os.write(wfd, _key(KEY_NAV, 1) + _key(KEY_BACKSPACE, 1))
                time.sleep(0.32)
                self.assertFalse(req.exists(), "pre-held Nav must prevent Back hold")
                os.write(wfd, _key(KEY_BACKSPACE, 0) + _key(KEY_NAV, 0))

                # 3) Out-of-range EV_KEY code (>= 768) and duplicate/unmatched releases
                #    must not underflow down_count or corrupt bitmap state.
                os.write(wfd, _key(768, 1) + _key(768, 0))
                os.write(
                    wfd,
                    _key(KEY_NAV, 0) + _key(KEY_BACKSPACE, 0) + _key(KEY_BACKSPACE, 0),
                )

                # 4) SYN_DROPPED mid-hold cancels hold cleanly, and next fresh press
                #    (delivered in split <16 B chunks exercising mk.part) fires.
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                time.sleep(0.05)
                os.write(wfd, _ev(EV_SYN, SYN_DROPPED, 0))
                time.sleep(0.32)
                self.assertFalse(req.exists(), "SYN_DROPPED must cancel active hold")

                # Because SYN_DROPPED cleared the bitmap, a split fresh press fires cleanly.
                press = _key(KEY_BACKSPACE, 1)
                os.write(wfd, press[:7])
                time.sleep(0.03)
                os.write(wfd, press[7:])
                self._wait_mark_req(req, proc)
                req.unlink()
                os.write(wfd, _key(KEY_BACKSPACE, 0))
                time.sleep(0.15)  # clear 100 ms cooldown

                # 5) Drain-before-fire (B1): if ignition stalls past hold_ms while a Back
                #    release is already queued in mk.fd, draining before firing prevents a
                #    phantom diag-mark.req.
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                time.sleep(0.06)
                os.kill(proc.pid, signal.SIGSTOP)
                try:
                    os.write(wfd, _key(KEY_BACKSPACE, 0))
                    time.sleep(0.24)  # exceed 220 ms hold_ms while stopped
                finally:
                    os.kill(proc.pid, signal.SIGCONT)
                time.sleep(0.15)
                self.assertFalse(
                    req.exists(), "queued Back release must prevent phantom fire after stall"
                )

                (ram / "boot-id").unlink()
                _, err = proc.communicate(timeout=3)
                self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
            finally:
                if wfd >= 0:
                    os.close(wfd)
                self._cleanup_proc(proc)

    def test_mark_cooldown_and_eexist_preservation(self):
        ig = host_ignition()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram, _data, _acc, env = self._setup_env(root)
            fifo = root / "mark.fifo"
            os.mkfifo(fifo)
            armed = ram / "diag-armed"
            armed.write_text("")
            armed.chmod(0o600)
            req = ram / "diag-mark.req"
            env["OC_HOST_MARK_INPUT"] = str(fifo)
            env["OC_HOST_MARK_HOLD_MS"] = "140"
            env["OC_HOST_MARK_COOLDOWN_MS"] = "800"
            proc = subprocess.Popen(
                [str(ig), BOOT_ID], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            )
            wfd = -1
            try:
                self._wait_locked(ram / "ignition.lock", proc)
                wfd = self._open_fifo_writer(fifo, proc)

                # Hold #1 fires.
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                self._wait_mark_req(req, proc)
                t_first = time.monotonic()
                req.unlink()
                os.write(wfd, _key(KEY_BACKSPACE, 0))

                # Hold #2 inside 800 ms cooldown is suppressed.
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                time.sleep(0.28)
                self.assertFalse(req.exists(), "second hold inside cooldown must be suppressed")
                os.write(wfd, _key(KEY_BACKSPACE, 0))

                # Wait past cooldown -> Hold #3 fires.
                rem = (t_first + 0.88) - time.monotonic()
                if rem > 0:
                    time.sleep(rem)
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                self._wait_mark_req(req, proc)
                t_third = time.monotonic()
                os.write(wfd, _key(KEY_BACKSPACE, 0))

                # Leave pending diag-mark.req in place with sentinel payload; Hold #4 past
                # cooldown ignores -EEXIST without clobbering the pending request.
                req.write_text("PENDING\n")
                rem = (t_third + 0.88) - time.monotonic()
                if rem > 0:
                    time.sleep(rem)
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                time.sleep(0.28)
                os.write(wfd, _key(KEY_BACKSPACE, 0))
                self.assertEqual(req.read_text(), "PENDING\n")

                (ram / "boot-id").unlink()
                _, err = proc.communicate(timeout=3)
                self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
            finally:
                if wfd >= 0:
                    os.close(wfd)
                self._cleanup_proc(proc)

    def test_mark_flood_non_starvation_disarm_and_eof_fail_open(self):
        ig = host_ignition()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram, data, acc, env = self._setup_env(root)
            rec = data / "record"
            fifo = root / "mark.fifo"
            os.mkfifo(fifo)
            armed = ram / "diag-armed"
            armed.write_text("")
            armed.chmod(0o600)
            req = ram / "diag-mark.req"
            env["OC_HOST_MARK_INPUT"] = str(fifo)
            env["OC_HOST_MARK_HOLD_MS"] = "350"
            env["OC_HOST_MARK_COOLDOWN_MS"] = "200"
            proc = subprocess.Popen(
                [str(ig), BOOT_ID], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            )
            wfd = -1
            stop_flood = threading.Event()
            flood_thread = None
            try:
                self._wait_locked(ram / "ignition.lock", proc)
                wfd = self._open_fifo_writer(fifo, proc)

                # 1) Continuous evdev key flood must NEVER starve ACC_Sense 1->0->1 polling.
                burst = (_key(KEY_A, 1) + _key(KEY_A, 0)) * 32

                def flood():
                    while not stop_flood.is_set():
                        try:
                            os.write(wfd, burst)
                        except OSError as exc:
                            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                                time.sleep(0.002)
                                continue
                            break
                        time.sleep(0.002)

                flood_thread = threading.Thread(target=flood, daemon=True)
                flood_thread.start()
                time.sleep(SLEEP_MS / 1000 * 2.5)
                _write_atomic(acc, "0\n", 0o644)
                self._wait_off(rec, BOOT_ID, timeout=2.5)
                _write_atomic(acc, "1\n", 0o644)
                self._wait_off(rec, "-", timeout=2.5)
                stop_flood.set()
                flood_thread.join(timeout=2.0)

                # 2) Wait briefly for FIFO flood backlog to clear, then press Back and
                #    disarm mid-hold while writer stays open: ignition closes input fd
                #    (writer gets EPIPE, subsequent non-blocking open gets ENXIO) and
                #    cancels the pending hold without exiting.
                time.sleep(0.08)
                back_deadline = time.monotonic() + 2.0
                while True:
                    try:
                        os.write(wfd, _key(KEY_BACKSPACE, 1))
                        break
                    except BlockingIOError:
                        if time.monotonic() >= back_deadline:
                            raise
                        time.sleep(0.01)
                time.sleep(0.05)
                armed.unlink()
                epipe_deadline = time.monotonic() + 3.0
                got_epipe = False
                while time.monotonic() < epipe_deadline:
                    try:
                        os.write(wfd, _ev(EV_SYN, SYN_REPORT, 0))
                    except BrokenPipeError:
                        got_epipe = True
                        break
                    except BlockingIOError:
                        pass
                    time.sleep(0.01)
                self.assertTrue(got_epipe, "ignition did not close input fd after disarm")
                os.close(wfd)
                wfd = -1
                self._wait_fifo_closed(fifo, proc)
                time.sleep(0.42)
                self.assertFalse(req.exists(), "disarm mid-hold must cancel hold")
                self.assertIsNone(proc.poll(), "ignition must stay alive after disarm")

                # 2b) Re-arming after disarm reopens input cleanly, does not resurrect
                #     the cancelled hold, and fires on a new solo Back hold.
                armed.write_text("")
                armed.chmod(0o600)
                wfd = self._open_fifo_writer(fifo, proc)
                time.sleep(0.42)
                self.assertFalse(req.exists(), "re-arm must not resurrect stale hold")
                os.write(wfd, _key(KEY_BACKSPACE, 1))
                self._wait_mark_req(req, proc)
                os.write(wfd, _key(KEY_BACKSPACE, 0))

                (ram / "boot-id").unlink()
                _, err = proc.communicate(timeout=3)
                self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
            finally:
                stop_flood.set()
                if flood_thread is not None:
                    flood_thread.join(timeout=2.0)
                if wfd >= 0:
                    os.close(wfd)
                self._cleanup_proc(proc)

        # 3) Immediate EOF on input fd & missing/invalid dev/input devices are strictly fail-open.
        for case in ("eof_file", "missing_input", "bad_dev_symlink"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as td:
                root = Path(td).resolve()
                ram, data, acc, env = self._setup_env(root)
                armed = ram / "diag-armed"
                armed.write_text("")
                armed.chmod(0o600)
                req = ram / "diag-mark.req"
                env["OC_HOST_MARK_HOLD_MS"] = "100"
                if case == "eof_file":
                    # Regular file with Back down followed immediately by EOF:
                    # EOF must reset hold state (no phantom fire) without killing ignition.
                    eof_f = root / "eof.bin"
                    eof_f.write_bytes(_key(KEY_BACKSPACE, 1))
                    env["OC_HOST_MARK_INPUT"] = str(eof_f)
                elif case == "missing_input":
                    env["OC_HOST_MARK_INPUT"] = str(root / "no-such-input")
                else:
                    # Unset OC_HOST_MARK_INPUT and plant escaping symlink + non-char event1.
                    dev_in = root / "dev/input"
                    dev_in.mkdir(parents=True)
                    (dev_in / "event1").write_bytes(_key(KEY_BACKSPACE, 1))
                    (dev_in / "keyboard0").symlink_to("../urandom")
                    (dev_in / "filtered-keyboard0").symlink_to("event1")
                proc = subprocess.Popen(
                    [str(ig), BOOT_ID], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
                )
                try:
                    self._wait_locked(ram / "ignition.lock", proc)
                    time.sleep(SLEEP_MS / 1000 * 3)
                    self.assertFalse(req.exists())
                    _write_atomic(acc, "0\n", 0o644)
                    self._wait_off(data / "record", BOOT_ID)
                    (ram / "boot-id").unlink()
                    _, err = proc.communicate(timeout=3)
                    self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
                finally:
                    self._cleanup_proc(proc)


if __name__ == "__main__":
    unittest.main()
