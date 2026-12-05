"""Offline unit tests for bench power (DPS-150), webcam/audio capture, phones, and doctor."""

from __future__ import annotations

import io
import json
import math
import os
import struct
import subprocess
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from open_connect import bench, capture, doctor, phones, power


def _make_dps150_dump(
    *,
    vin: float = 20.15,
    vset: float = 12.02,
    iset: float = 2.0,
    vout: float = 12.02,
    iout: float = 0.92,
    pout: float = 11.05,
    temp_c: float = 22.5,
    output_on: int = 1,
    protection: int = 0,
    cc_cv: int = 1,
) -> bytes:
    buf = bytearray(139)
    struct.pack_into("<fffffff", buf, 0, vin, vset, iset, vout, iout, pout, temp_c)
    struct.pack_into("<fffff", buf, 76, 30.0, 5.1, 150.0, 80.0, 5.0)
    struct.pack_into("<ff", buf, 99, 0.123, 1.456)
    buf[107] = output_on
    buf[108] = protection
    buf[109] = cc_cv
    return bytes(buf)


def _wrap_rx_packet(cmd: int, reg: int, payload: bytes) -> bytes:
    chk = (reg + len(payload) + sum(payload)) & 0xFF
    return bytes([0xF0, cmd, reg, len(payload)]) + payload + bytes([chk])


class _FakeDps150Serial:
    def __init__(self, responses: list[bytes], *, fail_on_write_idx: int | None = None) -> None:
        self._responses = list(responses)
        self._fail_on_write_idx = fail_on_write_idx
        self.writes: list[bytes] = []
        self.closed = False

    def reset_input_buffer(self) -> None:
        pass

    def write(self, data: bytes) -> int:
        idx = len(self.writes)
        self.writes.append(data)
        if self._fail_on_write_idx is not None and idx == self._fail_on_write_idx:
            raise OSError("simulated serial write error")
        return len(data)

    def flush(self) -> None:
        pass

    def read(self, _n: int) -> bytes:
        return self._responses.pop(0) if self._responses else b""

    def close(self) -> None:
        self.closed = True


class _FakeProc:
    def __init__(self, out_fh=None, payload: bytes = b"line1\nline2\n") -> None:
        self.terminated = False
        self.killed = False
        self.waited = False
        self.returncode = 0
        if out_fh is not None:
            out_fh.write(payload)
            out_fh.flush()

    def poll(self) -> int | None:
        return 0 if (self.terminated or self.killed) else None

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        self.waited = True
        return 0


class BenchInstrumentationTests(unittest.TestCase):
    def test_dps150_setpoint_write_structurally_forbidden(self) -> None:
        # Output enable 0xDB (0x00 / 0x01) is allowed
        self.assertEqual(
            power.build_packet(power.CMD_SET, power.REG_OUTPUT_ENABLE, b"\x01"),
            bytes([0xF1, 0xB1, 0xDB, 0x01, 0x01, 0xDD]),
        )
        # Writing voltage/current/OVP or non-boolean 0xDB is rejected
        for reg, data in (
            (0xC1, struct.pack("<f", 20.0)),
            (0xC2, struct.pack("<f", 5.0)),
            (0xDB, b"\x02"),
        ):
            with self.assertRaises(power.PowerError):
                power.build_packet(power.CMD_SET, reg, data)

    def test_dps150_packet_resync_nonfinite_and_c3_ordering(self) -> None:
        # Stray 0xF0 with huge length byte (0xFA) MUST NOT stall parsing of subsequent valid 0xFF frame
        dump = _make_dps150_dump(vout=12.02, iout=0.04, pout=0.48, output_on=1)
        valid_ff = _wrap_rx_packet(0xA1, 0xFF, dump)
        noisy = b"\xf0\xa1\xc3\xfa\x01\x02" + valid_ff
        parsed = power.parse_packets(noisy)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0][1], 0xFF)

        # Reject NaN/Inf floats
        bad_dump = _make_dps150_dump(iout=float("nan"))
        with self.assertRaises(power.PowerError):
            power.parse_full_dump(bad_dump)

        # Older 0xC3 BEFORE 0xFF must NOT overwrite 0xFF; newer 0xC3 AFTER 0xFF DOES update
        old_c3 = _wrap_rx_packet(0xA1, 0xC3, struct.pack("<fff", 1.0, 9.9, 9.9))
        new_c3 = _wrap_rx_packet(0xA1, 0xC3, struct.pack("<fff", 12.01, 0.88, 10.57))
        fake = _FakeDps150Serial([old_c3 + valid_ff, valid_ff + new_c3])
        with power.Dps150Client("/dev/cu.fake", serial_factory=lambda _p: fake) as psu:
            st_first = psu.read_status()
            self.assertEqual(st_first["iout_a"], 0.04)
            self.assertEqual(st_first["cmu_power_state"], "sleep")
            st_second = psu.read_status()
            self.assertEqual(st_second["iout_a"], 0.88)
            self.assertEqual(st_second["cmu_power_state"], "active")

    def test_dps150_client_cleanup_on_enter_and_body_errors(self) -> None:
        # Error during __enter__ still closes serial port
        fake_enter_fail = _FakeDps150Serial([], fail_on_write_idx=0)
        with self.assertRaises(OSError):
            with power.Dps150Client("/dev/cu.fake", serial_factory=lambda _p: fake_enter_fail):
                pass
        self.assertTrue(fake_enter_fail.closed)

        # Error inside body still sends disconnect(0) and closes serial port
        fake_body_fail = _FakeDps150Serial([])
        with self.assertRaises(RuntimeError):
            with power.Dps150Client("/dev/cu.fake", serial_factory=lambda _p: fake_body_fail):
                raise RuntimeError("boom")
        self.assertTrue(fake_body_fail.closed)
        self.assertEqual(
            fake_body_fail.writes[-1], power.build_packet(power.CMD_CONNECT, 0x00, b"\x00")
        )

        # set_output non-convergence raises PowerError
        still_on = _wrap_rx_packet(0xA1, 0xFF, _make_dps150_dump(output_on=1))
        fake_stuck = _FakeDps150Serial([still_on])
        with self.assertRaises(power.PowerError):
            with power.Dps150Client("/dev/cu.fake", serial_factory=lambda _p: fake_stuck) as psu:
                psu.set_output(False)
        self.assertTrue(fake_stuck.closed)

    def test_power_cycle_reports_bplus_left_off_exit_2_on_failure(self) -> None:
        dump_on = _wrap_rx_packet(0xA1, 0xFF, _make_dps150_dump(output_on=1))
        dump_off = _wrap_rx_packet(
            0xA1, 0xFF, _make_dps150_dump(output_on=0, vout=0.0, iout=0.0, pout=0.0)
        )
        fake = _FakeDps150Serial([dump_on, dump_off])

        buf = io.StringIO()
        with (
            mock.patch.object(power, "discover_dps150_port", return_value="/dev/cu.fake"),
            mock.patch.object(power, "_open_dps150_serial", return_value=fake),
            mock.patch.object(
                power.time,
                "sleep",
                side_effect=[None, None, KeyboardInterrupt("interrupted during off"), None],
            ),
            redirect_stdout(buf),
        ):
            rc = bench.main(["power", "cycle", "--off-seconds", "1", "--live"])
        self.assertEqual(rc, 2)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["outcome"], "unknown")
        self.assertTrue(out["bplus_left_off"])
        self.assertTrue(fake.closed)

    def test_resource_lock_validation_contention_and_hardening(self) -> None:
        with self.assertRaises(power.LockError):
            power.ResourceLock("../escape")
        with self.assertRaises(power.LockError):
            power.ResourceLock("")

        with tempfile.TemporaryDirectory() as td:
            lock_dir = Path(td) / "locks"
            lock_dir.mkdir(mode=0o700)
            # Contention fails with informative LockError
            with power.ResourceLock("testdev", owner="agent-a", directory=lock_dir):
                with self.assertRaises(power.LockError) as ctx:
                    with power.ResourceLock("testdev", owner="agent-b", directory=lock_dir):
                        pass
                self.assertIn("agent-a", str(ctx.exception))
            # Re-acquirable after release
            with power.ResourceLock("testdev", owner="agent-b", directory=lock_dir):
                pass
            # Group/world-readable lock file is rejected
            bad_path = lock_dir / "peripheral-badperm.lock"
            bad_path.write_text("", encoding="utf-8")
            os.chmod(bad_path, 0o644)
            with self.assertRaises(power.LockError):
                with power.ResourceLock("badperm", directory=lock_dir):
                    pass

    def test_dry_run_defaults_never_touch_hardware(self) -> None:
        cases = [
            ["power", "status"],
            ["power", "on"],
            ["power", "off"],
            ["power", "cycle", "--off-seconds", "3"],
            ["power", "sample", "--duration", "5"],
            ["cam", "list"],
            ["cam", "snap", "--output", "/tmp/x.jpg"],
            ["cam", "audio", "--output", "/tmp/x.wav", "--duration", "2"],
            ["phones", "status"],
            ["phones", "logs", "--bundle", "/tmp/pbundle"],
            ["doctor"],
        ]
        with (
            mock.patch.object(
                power, "ResourceLock", side_effect=AssertionError("lock opened in dry-run")
            ),
            mock.patch.object(
                capture, "ResourceLock", side_effect=AssertionError("lock opened in dry-run")
            ),
            mock.patch.object(subprocess, "Popen", side_effect=AssertionError("Popen in dry-run")),
            mock.patch.object(subprocess, "run", side_effect=AssertionError("run in dry-run")),
        ):
            for argv in cases:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bench.main(argv)
                self.assertEqual(rc, 0, msg=f"argv={argv}")
                out = json.loads(buf.getvalue())
                self.assertEqual(out["outcome"], "dry_run_not_executed")
                self.assertFalse(out["live"])

    def test_avfoundation_device_parser_screen_rejection_and_wav_rms(self) -> None:
        sample_stderr = (
            "[AVFoundation indev @ 0x1] AVFoundation video devices:\n"
            "[AVFoundation indev @ 0x1] [0] Capture screen 0\n"
            "[AVFoundation indev @ 0x1] [1] USB Camera VID:1133 PID:2085\n"
            "[AVFoundation indev @ 0x1] AVFoundation audio devices:\n"
            "[AVFoundation indev @ 0x1] [0] Unknown USB Audio Device\n"
            "[in#0 @ 0x2] [99] trailing noise must be ignored\n"
        )
        devs = capture.parse_avfoundation_devices(sample_stderr)
        self.assertEqual(len(devs["video"]), 2)
        self.assertEqual(len(devs["audio"]), 1)
        self.assertEqual(capture.select_default_device(devs["video"], kind="video"), 1)
        self.assertEqual(capture.select_default_device(devs["audio"], kind="audio"), 0)

        # Screen-capture-only video devices MUST raise CaptureError
        with self.assertRaises(capture.CaptureError):
            capture.select_default_device([{"index": 0, "name": "Capture screen 0"}], kind="video")

        with tempfile.TemporaryDirectory() as td:
            silent_wav = Path(td) / "silent.wav"
            tone_wav = Path(td) / "tone.wav"
            for path, amp in ((silent_wav, 0), (tone_wav, 16000)):
                with wave.open(str(path), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(8000)
                    samples = [
                        int(amp * math.sin(2.0 * math.pi * 440.0 * i / 8000.0)) for i in range(800)
                    ]
                    wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))

            m_silent = capture.analyze_wav_file(silent_wav)
            m_tone = capture.analyze_wav_file(tone_wav)
            self.assertFalse(m_silent["audio_present"])
            self.assertEqual(m_silent["rms_dbfs"], -120.0)
            self.assertTrue(m_tone["audio_present"])
            self.assertGreater(m_tone["rms_dbfs"], -12.0)

    def test_capture_live_snap_and_ffmpeg_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_jpg = Path(td) / "snap.jpg"

            def _fake_runner(cmd, **_kw):
                if "-list_devices" in cmd:
                    return subprocess.CompletedProcess(
                        cmd,
                        1,
                        "",
                        "[AVFoundation indev @ 0x1] AVFoundation video devices:\n"
                        "[AVFoundation indev @ 0x1] [0] USB Camera\n",
                    )
                if "signalstats" in " ".join(cmd):
                    return subprocess.CompletedProcess(
                        cmd, 0, "lavfi.signalstats.YAVG=80.5\nlavfi.signalstats.YMAX=240\n", ""
                    )
                out_jpg.write_bytes(b"\xff\xd8\xff\xd9")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with mock.patch.object(capture, "find_ffmpeg", return_value="/usr/bin/ffmpeg"):
                info = capture.capture_snapshot(out_jpg, runner=_fake_runner)
            self.assertEqual(info["mean_luma"], 80.5)
            self.assertFalse(info["frame_dark"])

            # Non-zero ffmpeg rc raises CaptureError
            with mock.patch.object(capture, "find_ffmpeg", return_value="/usr/bin/ffmpeg"):
                with self.assertRaises(capture.CaptureError):
                    capture.capture_snapshot(
                        Path(td) / "missing.jpg",
                        device_index=0,
                        runner=lambda cmd, **_kw: subprocess.CompletedProcess(
                            cmd, 1, "", "camera error"
                        ),
                    )

    def test_phone_parsers_and_timeout_handling(self) -> None:
        adb_out = (
            "List of devices attached\n"
            "31311JEHN16502         device usb:17825792X product:lynx model:Pixel_7a device:lynx\n"
            "10.94.100.55:5555      device model:Pixel_7a\n"
        )
        parsed = phones.parse_adb_devices(adb_out)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["transport"], "usb")
        self.assertEqual(parsed[1]["transport"], "tcpip")

        # TimeoutExpired in adb / idevice_id is caught cleanly (never crashes doctor)
        def _boom(*_a, **_kw):
            raise subprocess.TimeoutExpired(cmd=["adb"], timeout=6.0)

        with mock.patch.object(phones, "_find_tool", return_value="/usr/bin/fake"):
            res_a = phones.probe_android_phones(runner=_boom)
            res_i = phones.probe_ios_phones(runner=_boom)
        self.assertFalse(res_a["available"])
        self.assertIn("TimeoutExpired", res_a["error"])
        self.assertFalse(res_i["available"])
        self.assertIn("TimeoutExpired", res_i["error"])

    def test_capture_phone_logs_reaps_on_success_and_partial_spawn_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            created: list[_FakeProc] = []

            def _ok_popen(cmd, stdout=None, **_kw):
                p = _FakeProc(out_fh=stdout)
                created.append(p)
                return p

            with (
                mock.patch.object(
                    phones, "_find_tool", side_effect=lambda name: f"/usr/bin/{name}"
                ),
                mock.patch.object(phones.time, "sleep", return_value=None),
            ):
                res = phones.capture_phone_logs(
                    Path(td) / "b1",
                    duration_s=1.0,
                    android_serial="31311JEHN16502",
                    ios_udid="4aa23c7224012d49991cabaf0ba031c4b6a70dc9",
                    popen_factory=_ok_popen,
                )
            self.assertEqual(len(created), 2)
            self.assertTrue(all(p.terminated and p.waited for p in created))
            self.assertEqual(res["captured"]["android"]["lines"], 2)
            self.assertEqual(res["captured"]["ios"]["lines"], 2)

            # Partial spawn failure (2nd Popen raises) MUST terminate/reap the 1st process!
            first_procs: list[_FakeProc] = []

            def _partial_fail(cmd, stdout=None, **_kw):
                if not first_procs:
                    p = _FakeProc(out_fh=stdout)
                    first_procs.append(p)
                    return p
                raise OSError("idevicesyslog spawn failed")

            with mock.patch.object(
                phones, "_find_tool", side_effect=lambda name: f"/usr/bin/{name}"
            ):
                with self.assertRaises(OSError):
                    phones.capture_phone_logs(
                        Path(td) / "b2",
                        duration_s=1.0,
                        android_serial="31311JEHN16502",
                        ios_udid="4aa23c7224012d49991cabaf0ba031c4b6a70dc9",
                        popen_factory=_partial_fail,
                    )
            self.assertEqual(len(first_procs), 1)
            self.assertTrue(first_procs[0].terminated and first_procs[0].waited)

    def test_doctor_probes_ssh_protection_and_env_relay(self) -> None:
        sample = (
            "1234.56 4000.00\n---\n01234567-89ab-cdef-0123-456789abcdef\n---\nrelfs ro,noatime\n"
        )
        with mock.patch.object(doctor, "run_ssh", return_value=(0, sample, "")) as m_ssh:
            res = doctor._probe_cmu_ssh("cmu-bench", None)
        m_ssh.assert_called_once()
        self.assertEqual(m_ssh.call_args.args[:2], ("cmu-bench", None))
        self.assertTrue(res["ok"])
        self.assertTrue(res["rootfs_ro_verified"])

        # Invalid host rejected cleanly without traceback
        bad_host = doctor._probe_cmu_ssh("-oProxyCommand=evil", None)
        self.assertFalse(bad_host["ok"])

        # Tripped DPS-150 protection marks power_dps150 degraded
        with (
            mock.patch.object(doctor, "discover_dps150_port", return_value="/dev/cu.fake"),
            mock.patch.object(doctor, "ResourceLock"),
            mock.patch.object(doctor, "Dps150Client") as m_cli,
        ):
            m_cli.return_value.__enter__.return_value.read_status.return_value = {
                "protection": "OCP",
                "output_on": False,
            }
            p_res = doctor._probe_dps150()
        self.assertFalse(p_res["ok"])
        self.assertIn("OCP", p_res["error"])

        # Honors OC_ACC_RELAY_PORT
        with tempfile.NamedTemporaryFile() as tf:
            with mock.patch.dict(os.environ, {"OC_ACC_RELAY_PORT": tf.name}):
                r_res = doctor._probe_acc_relay()
            self.assertTrue(r_res["ok"])
            self.assertEqual(r_res["port"], tf.name)

    def test_doctor_aggregates_all_subsystems(self) -> None:
        with (
            mock.patch.object(doctor, "_probe_dps150", return_value={"ok": True, "vout_v": 12.02}),
            mock.patch.object(
                doctor, "_probe_acc_relay", return_value={"ok": True, "port": "/dev/cu.r"}
            ),
            mock.patch.object(
                doctor, "_probe_uart_port", return_value={"ok": True, "port": "/dev/cu.u"}
            ),
            mock.patch.object(
                doctor, "_probe_cmu_ssh", return_value={"ok": True, "uptime_s": 120.0}
            ),
            mock.patch.object(doctor, "_probe_camera", return_value={"ok": True}),
            mock.patch.object(
                doctor,
                "probe_android_phones",
                return_value={"available": True, "devices": [{"serial": "A1", "state": "device"}]},
            ),
            mock.patch.object(
                doctor, "probe_ios_phones", return_value={"available": True, "devices": []}
            ),
        ):
            rep = doctor.run_doctor()
            self.assertEqual(rep["outcome"], "ok")
            self.assertEqual(rep["degraded_subsystems"], [])


if __name__ == "__main__":
    unittest.main()
