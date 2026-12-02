"""Replace a voice's reference clip from an uploaded recording.

Design change (2026-12-02, owner request: "add my voice later through the
web portal"). PLAN-v2 §2.1 still holds where it matters: there are exactly
three hardcoded voices, all the owner's, and no endpoint creates a voice.
What is new is that the owner — logged in to the web UI, which calls the
API with the admin key — can replace the reference recording of one of the
two English voices instead of copying a WAV onto the server.

Guards:
- only ``mubashir-en-us`` / ``mubashir-en-gb``; Urdu is refused (its engine
  is gated — no reference is accepted for a voice that cannot be served);
- the caller must confirm the recording is their own voice
  (``X-Own-Voice-Confirmed: true``);
- the ``AUD-20261023*`` recordings (other people) are refused by name;
- size, duration and decodability are checked; the clip is converted
  server-side with ffmpeg to 48 kHz, 16-bit, mono WAV and swapped in
  atomically, so a synthesis never reads a half-written file.

The uploaded audio is never logged and never kept outside the reference
folder (the temporary input file is deleted).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .reference_library import ClipStore, new_temp_wav
from .voices import ENGLISH_VOICE_IDS, URDU_VOICE_ID

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # a 10-minute voice note is ~5 MB of opus
MIN_SECONDS = 5.0
# Chatterbox only uses the best 15 s of a reference (api/reference_library.py),
# so very long clips only cost disk: 5 minutes is plenty.
MAX_SECONDS = 300.0
# Urdu (OmniVoice): the clip is used whole with its transcript — OmniVoice
# only trims clips when it has no transcript, and then needs a 1.6 GB ASR
# model. 5-20 s keeps the clip and the typed transcript in step.
MAX_URDU_SECONDS = 20.0
MAX_TRANSCRIPT_CHARS = 1000
FFMPEG_TIMEOUT_S = 120
REFUSED_NAME_PREFIXES = ("AUD-20261023",)


class UploadRejected(Exception):
    """Maps to an HTTP error with a stable ``code``."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def check_voice(voice_id: str, urdu_enabled: bool = False) -> None:
    if voice_id == URDU_VOICE_ID:
        if urdu_enabled:
            return
        raise UploadRejected(
            503,
            "engine_unavailable",
            "The Urdu engine is not installed (re-run the installer with --urdu), so no "
            "Urdu reference is accepted. No fallback voice is used.",
        )
    if voice_id not in ENGLISH_VOICE_IDS:
        raise UploadRejected(
            400,
            "unknown_voice",
            f"Unknown voice_id: {voice_id}. Uploads: mubashir-en-us, mubashir-en-gb.",
        )


def check_filename(filename: str) -> None:
    base = os.path.basename(filename or "")
    if base.startswith(REFUSED_NAME_PREFIXES):
        raise UploadRejected(
            400,
            "refused_recording",
            "This recording is someone else's voice (AUD-20261023). Only upload "
            "recordings of your own voice.",
        )


def _ffmpeg_paths() -> tuple[str, str]:
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise UploadRejected(
            503, "converter_unavailable", "ffmpeg is not installed on the API server."
        )
    return ffmpeg, ffprobe


def probe_seconds(ffprobe: str, path: Path) -> float:
    out = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        timeout=FFMPEG_TIMEOUT_S,
        check=False,
    )
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 0.0


def replace_reference(
    ref_dir: Path,
    voice_id: str,
    data: bytes,
    transcript: str = "",
    urdu_enabled: bool = False,
    original_name: str = "",
) -> dict[str, Any]:
    """Convert ``data`` and ADD it as a recording of ``voice_id``.

    Since 2026-12-02 a voice keeps several recordings; the active reference
    (``<voice_id>.wav``) is rebuilt from the best material across all of
    them (api/reference_library.py). Urdu also needs ``transcript`` (what is
    said in the clip, any language). Returns the new clip, all clips and the
    selection. Blocking (runs ffmpeg) — call it off the event loop. Raises
    ``UploadRejected`` on any refusal.
    """
    check_voice(voice_id, urdu_enabled)
    is_urdu = voice_id == URDU_VOICE_ID
    transcript = " ".join(transcript.split())
    if is_urdu and not transcript:
        raise UploadRejected(
            400,
            "transcript_required",
            "Type exactly what you say in the recording (any language) — the Urdu "
            "engine needs it to copy your voice.",
        )
    if len(transcript) > MAX_TRANSCRIPT_CHARS:
        raise UploadRejected(400, "transcript_too_long", "The transcript is too long.")
    if not data:
        raise UploadRejected(400, "empty_upload", "The uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadRejected(
            413, "too_large", f"Recording is over {MAX_UPLOAD_BYTES // (1024 * 1024)} MB."
        )
    ffmpeg, ffprobe = _ffmpeg_paths()
    ref_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="xploclone-upload-") as tmp:
        src = Path(tmp) / "input"
        src.write_bytes(data)
        # Converted inside the voice's clip folder (same filesystem), so the
        # move into the store is atomic.
        partial = new_temp_wav(ref_dir, voice_id)
        try:
            result = subprocess.run(
                [
                    ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
                    "-vn", "-ac", "1", "-ar", "48000", "-sample_fmt", "s16", "-f", "wav",
                    str(partial),
                ],
                capture_output=True,
                timeout=FFMPEG_TIMEOUT_S,
                check=False,
            )  # fmt: skip
            if result.returncode != 0 or partial.stat().st_size <= 44:
                raise UploadRejected(
                    400,
                    "not_audio",
                    "Could not read that file as audio. Try wav, mp3, m4a or opus.",
                )
            seconds = probe_seconds(ffprobe, partial)
            if seconds < MIN_SECONDS:
                raise UploadRejected(
                    400,
                    "too_short",
                    f"Recording is {seconds:.1f} s; at least {MIN_SECONDS:.0f} s of speech is "
                    "needed (about 15 s of clean, continuous speech is ideal).",
                )
            if seconds > MAX_SECONDS:
                raise UploadRejected(
                    400, "too_long", f"Recording is longer than {MAX_SECONDS / 60:.0f} minutes."
                )
            if is_urdu and seconds > MAX_URDU_SECONDS:
                raise UploadRejected(
                    400,
                    "too_long",
                    f"For Urdu use a clip of 5-{MAX_URDU_SECONDS:.0f} s (this one is "
                    f"{seconds:.1f} s). Cut a short part and type exactly what is said in it.",
                )
            try:
                stored = ClipStore(ref_dir).add(voice_id, partial, original_name, transcript)
            except ValueError as exc:  # too many clips
                raise UploadRejected(409, "too_many_clips", str(exc)) from exc
            return {"duration_s": round(seconds, 1), **stored}
        except subprocess.TimeoutExpired as exc:
            raise UploadRejected(400, "not_audio", "Converting the recording timed out.") from exc
        finally:
            partial.unlink(missing_ok=True)
