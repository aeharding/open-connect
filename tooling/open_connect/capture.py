"""Serialized bench webcam snapshot and microphone audio capture via ffmpeg.

Obeys AGENTS.md camera serialization via ``ResourceLock("camera")`` and defaults
to a dry run unless ``--live`` is passed.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import wave
from array import array
from pathlib import Path
from typing import Any

from open_connect.ops import _terminate_and_reap, utc_now
from open_connect.power import LockError, ResourceLock, _install_sigterm_as_keyboard_interrupt

DEFAULT_VIDEO_SIZE = "1280x720"
DEFAULT_WARMUP_FRAMES = 15
AUDIO_PRESENT_DBFS = -42.0
_VIDEO_SIZE_RE = re.compile(r"^\d{2,4}x\d{2,4}$")
_AVF_DEVICE_LINE_RE = re.compile(r"^\[AVFoundation indev @ [^\]]+\]\s+\[(\d+)\]\s+(.+?)\s*$")


class CaptureError(RuntimeError):
    """Raised when webcam or microphone discovery/capture fails."""


def find_ffmpeg() -> str:
    """Locate ffmpeg on PATH or standard Homebrew prefix."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    raise CaptureError("ffmpeg not found on PATH or /opt/homebrew/bin/ffmpeg")


def parse_avfoundation_devices(stderr_text: str) -> dict[str, list[dict[str, Any]]]:
    """Parse ``ffmpeg -f avfoundation -list_devices true -i ""`` output."""
    video: list[dict[str, Any]] = []
    audio: list[dict[str, Any]] = []
    section: str | None = None
    for line in stderr_text.splitlines():
        if "AVFoundation video devices:" in line:
            section = "video"
            continue
        if "AVFoundation audio devices:" in line:
            section = "audio"
            continue
        if section is None:
            continue
        m = _AVF_DEVICE_LINE_RE.match(line)
        if not m:
            if not line.startswith("[AVFoundation indev @"):
                section = None
            continue
        idx = int(m.group(1))
        name = m.group(2).strip()
        entry = {"index": idx, "name": name}
        if section == "video":
            video.append(entry)
        else:
            audio.append(entry)
    return {"video": video, "audio": audio}


def list_avfoundation_devices(*, runner=subprocess.run) -> dict[str, list[dict[str, Any]]]:
    """Enumerate macOS AVFoundation video and audio devices."""
    ffmpeg = find_ffmpeg()
    res = runner(
        [ffmpeg, "-nostdin", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=8.0,
    )
    return parse_avfoundation_devices(res.stderr or "")


def select_default_device(devices: list[dict[str, Any]], *, kind: str) -> int:
    """Pick the first non-screen-capture USB camera or microphone."""
    if not devices:
        raise CaptureError(f"No AVFoundation {kind} devices found")
    for dev in devices:
        low = dev["name"].lower()
        if "capture screen" in low:
            continue
        if "usb" in low or "camera" in low or "logitech" in low:
            return int(dev["index"])
    for dev in devices:
        if "capture screen" not in dev["name"].lower():
            return int(dev["index"])
    if kind == "video":
        raise CaptureError(
            "No physical camera found (only screen-capture devices present); "
            "connect the bench webcam or pass --device explicitly."
        )
    return int(devices[0]["index"])


def analyze_wav_file(path: Path) -> dict[str, Any]:
    """Compute chunked pure-Python RMS dBFS, peak dBFS, and audio_present on 16-bit PCM WAV."""
    try:
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            if sampwidth != 2:
                raise CaptureError(f"Expected 16-bit PCM WAV, got {sampwidth * 8}-bit")
            total_samples = 0
            sq_sum = 0.0
            peak = 0
            while True:
                raw = wf.readframes(16384)
                if not raw:
                    break
                usable = len(raw) - (len(raw) % 2)
                if usable == 0:
                    break
                arr = array("h")
                arr.frombytes(raw[:usable])
                if sys.byteorder != "little":
                    arr.byteswap()
                total_samples += len(arr)
                for s in arr:
                    a = -s if s < 0 else s
                    if a > peak:
                        peak = a
                    sq_sum += s * s
    except (wave.Error, struct.error, EOFError) as exc:
        raise CaptureError(f"Invalid WAV file {path}: {exc}") from exc

    if total_samples == 0:
        return {
            "sample_rate_hz": framerate,
            "channels": channels,
            "duration_s": 0.0,
            "rms_dbfs": -120.0,
            "peak_dbfs": -120.0,
            "audio_present": False,
        }
    rms = math.sqrt(sq_sum / total_samples)
    rms_dbfs = round(20.0 * math.log10(rms / 32768.0), 2) if rms > 0 else -120.0
    peak_dbfs = round(20.0 * math.log10(peak / 32768.0), 2) if peak > 0 else -120.0
    return {
        "sample_rate_hz": framerate,
        "channels": channels,
        "duration_s": round(nframes / framerate, 3) if framerate else 0.0,
        "rms_dbfs": rms_dbfs,
        "peak_dbfs": peak_dbfs,
        "audio_present": rms_dbfs > AUDIO_PRESENT_DBFS,
    }


def _run_ffmpeg_managed(cmd: list[str], *, timeout: float) -> tuple[int, str, str]:
    """Run ffmpeg with clean termination/reaping on TimeoutExpired or KeyboardInterrupt."""
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        out_b, err_b = proc.communicate(timeout=timeout)
        return proc.returncode, out_b.decode("utf-8", "replace"), err_b.decode("utf-8", "replace")
    except BaseException:
        _terminate_and_reap(proc, grace=2.0)
        raise


def _probe_image_luma(ffmpeg: str, image_path: Path, *, runner=None) -> dict[str, Any]:
    """Extract average luma via ffmpeg signalstats (best-effort, non-fatal)."""
    cmd = [
        ffmpeg,
        "-nostdin",
        "-v",
        "info",
        "-i",
        str(image_path),
        "-vf",
        "signalstats,metadata=print:file=-",
        "-f",
        "null",
        "-",
    ]
    if runner is not None:
        res = runner(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8.0)
        text = (res.stdout or "") + "\n" + (res.stderr or "")
    else:
        _rc, out, err = _run_ffmpeg_managed(cmd, timeout=8.0)
        text = out + "\n" + err
    m_avg = re.search(r"lavfi\.signalstats\.YAVG=([\d.]+)", text)
    m_max = re.search(r"lavfi\.signalstats\.YMAX=([\d.]+)", text)
    if not m_avg:
        return {}
    yavg = round(float(m_avg.group(1)), 2)
    ymax = round(float(m_max.group(1)), 2) if m_max else None
    return {
        "mean_luma": yavg,
        "max_luma": ymax,
        "frame_dark": yavg < 12.0,
    }


def capture_snapshot(
    output: Path,
    *,
    device_index: int | None = None,
    size: str = DEFAULT_VIDEO_SIZE,
    warmup_frames: int = DEFAULT_WARMUP_FRAMES,
    framerate: int = 30,
    runner=None,
) -> dict[str, Any]:
    """Capture one JPEG snapshot from the bench webcam (callers must hold ResourceLock('camera'))."""
    if not _VIDEO_SIZE_RE.fullmatch(size):
        raise CaptureError(f"Invalid --size {size!r}; expected WIDTHxHEIGHT (e.g. 1280x720)")
    if device_index is not None and device_index < 0:
        raise CaptureError(f"Invalid --device {device_index}; must be >= 0")
    ffmpeg = find_ffmpeg()
    if device_index is None:
        devs = list_avfoundation_devices(runner=runner or subprocess.run)
        device_index = select_default_device(devs["video"], kind="video")
    output.parent.mkdir(parents=True, exist_ok=True)
    vf = f"select=gte(n\\,{max(0, warmup_frames)})"
    cmd = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-f",
        "avfoundation",
        "-framerate",
        str(framerate),
        "-video_size",
        size,
        "-i",
        str(device_index),
        "-vf",
        vf,
        "-frames:v",
        "1",
        "-update",
        "1",
        str(output),
    ]
    if runner is not None:
        res = runner(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15.0)
        rc, stderr = res.returncode, res.stderr or ""
    else:
        rc, _out, stderr = _run_ffmpeg_managed(cmd, timeout=15.0)
    if rc != 0 or not output.exists():
        tail = "\n".join(stderr.splitlines()[-6:])
        raise CaptureError(f"ffmpeg snapshot failed (rc={rc}): {tail}")
    info: dict[str, Any] = {
        "output": str(output),
        "bytes": output.stat().st_size,
        "device_index": device_index,
        "size": size,
        "warmup_frames": warmup_frames,
    }
    try:
        info.update(_probe_image_luma(ffmpeg, output, runner=runner))
    except Exception:
        pass
    return info


def capture_audio(
    output: Path,
    *,
    device_index: int | None = None,
    duration_s: float = 3.0,
    runner=None,
) -> dict[str, Any]:
    """Record mono 48 kHz WAV audio from the bench mic (callers must hold ResourceLock('camera'))."""
    if device_index is not None and device_index < 0:
        raise CaptureError(f"Invalid --device {device_index}; must be >= 0")
    ffmpeg = find_ffmpeg()
    if device_index is None:
        devs = list_avfoundation_devices(runner=runner or subprocess.run)
        device_index = select_default_device(devs["audio"], kind="audio")
    output.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-f",
        "avfoundation",
        "-i",
        f":{device_index}",
        "-t",
        f"{duration_s:.2f}",
        "-ac",
        "1",
        "-ar",
        "48000",
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(output),
    ]
    if runner is not None:
        res = runner(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=duration_s + 10.0,
        )
        rc, stderr = res.returncode, res.stderr or ""
    else:
        rc, _out, stderr = _run_ffmpeg_managed(cmd, timeout=duration_s + 10.0)
    if rc != 0 or not output.exists():
        tail = "\n".join(stderr.splitlines()[-6:])
        raise CaptureError(f"ffmpeg audio capture failed (rc={rc}): {tail}")
    metrics = analyze_wav_file(output)
    return {
        "output": str(output),
        "bytes": output.stat().st_size,
        "device_index": device_index,
        **metrics,
    }


def cam_main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``oc bench cam``."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--live",
        action="store_true",
        default=argparse.SUPPRESS,
        help="access webcam / microphone",
    )

    parser = argparse.ArgumentParser(
        prog="oc bench cam",
        description=(
            "Serialized bench webcam snapshot and USB microphone audio capture. "
            "Dry-run by default; pass --live to access AVFoundation devices."
        ),
        parents=[common],
    )
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("list", parents=[common], help="list AVFoundation video and audio devices")

    p_snap = sub.add_parser(
        "snap", parents=[common], help="capture one JPEG snapshot of the CMU bench display"
    )
    p_snap.add_argument("--output", type=Path, required=True, help="output JPEG path")
    p_snap.add_argument(
        "--size", default=DEFAULT_VIDEO_SIZE, help="capture resolution (default: 1280x720)"
    )
    p_snap.add_argument(
        "--device", type=int, default=None, help="explicit AVFoundation video index"
    )
    p_snap.add_argument("--warmup-frames", type=int, default=DEFAULT_WARMUP_FRAMES)

    p_aud = sub.add_parser(
        "audio",
        parents=[common],
        help="record WAV audio from the bench microphone and measure RMS/peak dBFS",
    )
    p_aud.add_argument("--output", type=Path, required=True, help="output WAV path")
    p_aud.add_argument(
        "--duration", type=float, default=3.0, help="recording duration in seconds (default: 3.0)"
    )
    p_aud.add_argument("--device", type=int, default=None, help="explicit AVFoundation audio index")

    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    live = bool(getattr(args, "live", False))

    if args.action == "audio":
        if not (0.2 <= args.duration <= 120.0):
            parser.error("--duration must be between 0.2 and 120.0 seconds")
        if args.device is not None and args.device < 0:
            parser.error("--device must be >= 0")
    if args.action == "snap":
        if not (0 <= args.warmup_frames <= 120):
            parser.error("--warmup-frames must be between 0 and 120")
        if not _VIDEO_SIZE_RE.fullmatch(args.size):
            parser.error("--size must match WIDTHxHEIGHT (e.g. 1280x720)")
        if args.device is not None and args.device < 0:
            parser.error("--device must be >= 0")

    if not live:
        preview: dict[str, Any] = {
            "outcome": "dry_run_not_executed",
            "live": False,
            "action": args.action,
        }
        if args.action in ("snap", "audio"):
            preview["output"] = str(args.output)
        print(json.dumps(preview, indent=2))
        return 0

    prev_sigterm = _install_sigterm_as_keyboard_interrupt()
    try:
        owner = os.environ.get("HC_TERMINAL_ID") or f"oc-{os.getpid()}"
        if args.action == "list":
            devs = list_avfoundation_devices()
            print(json.dumps({"outcome": "ok", "timestamp": utc_now(), "devices": devs}, indent=2))
            return 0
        with ResourceLock("camera", owner=owner, purpose=f"cam {args.action}"):
            if args.action == "snap":
                res = capture_snapshot(
                    args.output,
                    device_index=args.device,
                    size=args.size,
                    warmup_frames=args.warmup_frames,
                )
                print(
                    json.dumps({"outcome": "ok", "timestamp": utc_now(), "snapshot": res}, indent=2)
                )
                return 0
            if args.action == "audio":
                res = capture_audio(
                    args.output,
                    device_index=args.device,
                    duration_s=args.duration,
                )
                print(json.dumps({"outcome": "ok", "timestamp": utc_now(), "audio": res}, indent=2))
                return 0
    except (
        CaptureError,
        LockError,
        OSError,
        subprocess.TimeoutExpired,
        wave.Error,
        struct.error,
        KeyboardInterrupt,
    ) as exc:
        print(json.dumps({"outcome": "error", "error": f"{type(exc).__name__}: {exc}"}, indent=2))
        return 1
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
    return 1
