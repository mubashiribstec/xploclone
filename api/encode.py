"""ffmpeg helpers on finished audio: MP3 output and speaking speed.

Watermark (measured 2026-12-23 on real Nano and Qwen output, unmarked control
0.0): PerTh scores 1.0 after a 0.8-1.3x speed change AND after 128k MP3, so
neither changes the watermark label of an engine.
"""

from __future__ import annotations

import shutil
import subprocess

MP3_BITRATE = "128k"
SPEED_MIN, SPEED_MAX = 0.8, 1.3  # the range the watermark was measured on
TIMEOUT_S = 120


class EncodeError(RuntimeError):
    pass


def _ffmpeg(args: list[str], data: bytes) -> bytes:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise EncodeError("ffmpeg is not installed on the API server.")
    try:
        done = subprocess.run(
            [exe, "-hide_banner", "-loglevel", "error", *args, "-"],
            input=data, capture_output=True, timeout=TIMEOUT_S, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise EncodeError("Converting the audio timed out.") from exc
    if done.returncode != 0 or not done.stdout:
        raise EncodeError("Converting the audio failed.")
    return done.stdout


def _raw(sample_rate: int) -> list[str]:
    return ["-f", "s16le", "-ar", str(sample_rate), "-ac", "1"]


def pcm16_to_mp3(pcm16: bytes, sample_rate: int) -> bytes:
    raw = [*_raw(sample_rate), "-i", "-"]
    return _ffmpeg([*raw, "-c:a", "libmp3lame", "-b:a", MP3_BITRATE, "-f", "mp3"], pcm16)


def wav_to_mp3(wav: bytes) -> bytes:
    return _ffmpeg(["-i", "-", "-c:a", "libmp3lame", "-b:a", MP3_BITRATE, "-f", "mp3"], wav)


def change_speed(pcm16: bytes, sample_rate: int, speed: float) -> bytes:
    """Faster / slower speech at the same pitch (ffmpeg ``atempo``)."""
    if abs(speed - 1.0) < 0.005 or not pcm16:
        return pcm16
    raw = _raw(sample_rate)
    return _ffmpeg([*raw, "-i", "-", "-af", f"atempo={speed:.3f}", *raw], pcm16)
