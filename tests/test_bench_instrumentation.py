"""Offline unit tests for bench power (DPS-150), webcam/audio capture, phones, and doctor."""

from __future__ import annotations

import io
import json
import math
import struct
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
    def __init__(self, responses: list[bytes]) -> None:
        self._responses = list(responses)
        self.writes: list[bytes] = []
        self.closed = False

    def reset_input_buffer(self) -> None:
        pass

    def write(self, data: bytes) -> int:
        self.writes.append(data)
        return len(data)

    def flush(self) -> None:
        pass

    def read(self, _n: int) -> bytes:
        return self._responses.pop(0) if self._responses else b""

    def close(self) -> None:
        self.closed = True


class BenchInstrumentationTests(unittest.TestCase):
    def test_dps150_packet_framing_and_full_dump_parse(self) -> None:
        pkt = power.build_packet(power.CMD_CONNECT, 0x00, b"\x01")
        self.assertEqual(pkt, bytes([0xF1, 0xC1, 0x00, 0x01, 0x01, 0x02]))

        dump = _make_dps150_dump(vout=12.02, iout=0.04, pout=0.48, output_on=1)
        frame = b"\x00\x99" + _wrap_rx_packet(0xA1, 0xFF, dump)
        parsed = power.parse_packets(frame)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0][1], 0xFF)

        st = power.parse_full_dump(parsed[0][2])
        self.assertTrue(st["output_on"])
        self.assertEqual(st["cmu_power_state"], "sleep")
        self.assertEqual(st["vout_v"], 12.02)
        self.assertEqual(st["mode"], "CV")
        self.assertEqual(st["protection"], "NONE")

        # Corrupted checksum must be skipped
        bad = bytearray(_wrap_rx_packet(0xA1, 0xFF, dump))
        bad[-1] ^= 0xFF
        self.assertEqual(power.parse_packets(bytes(bad)), [])

    def test_dps150_client_status_and_output_toggle(self) -> None:
        dump_on = _wrap_rx_packet(0xA1, 0xFF, _make_dps150_dump(output_on=1, iout=0.95))
        dump_off = _wrap_rx_packet(
            0xA1, 0xFF, _make_dps150_dump(output_on=0, vout=0.0, iout=0.0, pout=0.0)
        )
        fake = _FakeDps150Serial([dump_on, dump_off])

        with power.Dps150Client("/dev/cu.fake", serial_factory=lambda _p: fake) as psu:
            st1 = psu.read_status()
            self.assertEqual(st1["cmu_power_state"], "active")
            st2 = psu.set_output(False)
            self.assertFalse(st2["output_on"])
            self.assertEqual(st2["cmu_power_state"], "off")

        self.assertTrue(fake.closed)
        # First packet is connect(1), last packet is disconnect(0)
        self.assertEqual(fake.writes[0], power.build_packet(power.CMD_CONNECT, 0x00, b"\x01"))
        self.assertEqual(fake.writes[-1], power.build_packet(power.CMD_CONNECT, 0x00, b"\x00"))
        # Output-off write uses register 0xDB only (never voltage/current registers)
        self.assertIn(
            power.build_packet(power.CMD_SET, power.REG_OUTPUT_ENABLE, b"\x00"), fake.writes
        )

    def test_dry_run_defaults_for_all_new_subcommands(self) -> None:
        cases = [
            ["power", "status"],
            ["power", "cycle", "--off-seconds", "3"],
            ["cam", "snap", "--output", "/tmp/x.jpg"],
            ["cam", "audio", "--output", "/tmp/x.wav", "--duration", "2"],
            ["phones", "status"],
            ["phones", "logs", "--bundle", "/tmp/pbundle"],
            ["doctor"],
        ]
        for argv in cases:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = bench.main(argv)
            self.assertEqual(rc, 0, msg=f"argv={argv}")
            out = json.loads(buf.getvalue())
            self.assertEqual(out["outcome"], "dry_run_not_executed")
            self.assertFalse(out["live"])

    def test_avfoundation_device_parser_and_wav_rms(self) -> None:
        sample_stderr = (
            "[AVFoundation indev @ 0x1] AVFoundation video devices:\n"
            "[AVFoundation indev @ 0x1] [0] Capture screen 0\n"
            "[AVFoundation indev @ 0x1] [1] USB Camera VID:1133 PID:2085\n"
            "[AVFoundation indev @ 0x1] AVFoundation audio devices:\n"
            "[AVFoundation indev @ 0x1] [0] Unknown USB Audio Device\n"
        )
        devs = capture.parse_avfoundation_devices(sample_stderr)
        self.assertEqual(len(devs["video"]), 2)
        self.assertEqual(capture.select_default_device(devs["video"], kind="video"), 1)
        self.assertEqual(capture.select_default_device(devs["audio"], kind="audio"), 0)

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

    def test_phone_parsers(self) -> None:
        adb_out = (
            "List of devices attached\n"
            "31311JEHN16502         device usb:17825792X product:lynx model:Pixel_7a device:lynx\n"
            "10.94.100.55:5555      device model:Pixel_7a\n"
        )
        parsed = phones.parse_adb_devices(adb_out)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["transport"], "usb")
        self.assertEqual(parsed[0]["model"], "Pixel_7a")
        self.assertEqual(parsed[1]["transport"], "tcpip")

        bat = phones.parse_android_battery(
            "  AC powered: true\n  USB powered: false\n  level: 98\n"
        )
        self.assertEqual(bat["battery_pct"], 98)
        self.assertEqual(bat["powered_by"], ["ac"])

        pwr = phones.parse_android_power_state("  mWakefulness=Awake\n")
        self.assertTrue(pwr["screen_awake"])

    def test_doctor_probe_cmu_ssh_parses_live_response(self) -> None:
        sample = (
            "1234.56 4000.00\n---\n01234567-89ab-cdef-0123-456789abcdef\n---\nrelfs ro,noatime\n"
        )
        with mock.patch.object(doctor, "run_ssh", return_value=(0, sample, "")) as m_ssh:
            res = doctor._probe_cmu_ssh("cmu-bench", None)
        m_ssh.assert_called_once()
        self.assertEqual(m_ssh.call_args.args[:2], ("cmu-bench", None))
        self.assertTrue(res["ok"])
        self.assertEqual(res["uptime_s"], 1234.56)
        self.assertTrue(res["rootfs_ro_verified"])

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

        # Degraded when SSH is offline
        with (
            mock.patch.object(doctor, "_probe_dps150", return_value={"ok": True}),
            mock.patch.object(doctor, "_probe_acc_relay", return_value={"ok": True}),
            mock.patch.object(doctor, "_probe_uart_port", return_value={"ok": True}),
            mock.patch.object(
                doctor, "_probe_cmu_ssh", return_value={"ok": False, "error": "timeout"}
            ),
            mock.patch.object(doctor, "_probe_camera", return_value={"ok": True}),
            mock.patch.object(
                doctor, "probe_android_phones", return_value={"available": True, "devices": []}
            ),
            mock.patch.object(
                doctor, "probe_ios_phones", return_value={"available": True, "devices": []}
            ),
        ):
            rep2 = doctor.run_doctor()
            self.assertEqual(rep2["outcome"], "degraded")
            self.assertEqual(sorted(rep2["degraded_subsystems"]), ["cmu_ssh", "phones"])


if __name__ == "__main__":
    unittest.main()
