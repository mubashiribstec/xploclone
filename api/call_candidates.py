"""Call recording -> candidate clips of the owner's voice (Step 3b, 2026-12-14).

Flow (Voices page → "From a call recording"):
1. The owner uploads a recorded call and confirms two things: it is their own
   voice, and the other person agreed to the call being processed.
2. ``api/call_extract.py`` finds the owner's speech by matching it against
   the voice's EXISTING recording. The call itself and the other person's
   speech are never stored: the decoded call lives in a temp folder that is
   deleted when this function returns, and only the owner's segments are cut
   out.
3. The owner's segments become up to 6 **candidates** (5–20 s each) in a
   separate slot, ``<ref_dir>/<voice>/call-candidates/``. A candidate is
   NEVER a reference by itself: the owner listens and presses "Add as a
   recording" — then it goes through the normal recording rules (scoring;
   the voice changes only when the owner accepts it, ND-P1). A new call
   replaces candidates that were not added.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
import uuid
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from . import call_extract as ce
from .reference_library import ClipStore, new_temp_wav, read_wav, write_wav
from .reference_upload import FFMPEG_TIMEOUT_S, UploadRejected, _ffmpeg_paths, check_filename

MAX_CALL_BYTES = 200 * 1024 * 1024
MAX_CALL_SECONDS = 3600.0
MIN_CANDIDATE_S = 5.0
MAX_CANDIDATE_S = 20.0
MAX_CANDIDATES = 6
GAP_S = 0.25
OUT_SR = 48000

# (window embedder, enrolment embedder); built from the English engine's
# voice encoder by the caller (api/routes/calls.py), faked in tests.
Embedders = tuple[ce.Embedder, Callable[[np.ndarray], np.ndarray]]


def _dir(ref_dir: Path, voice_id: str) -> Path:
    return Path(ref_dir) / voice_id / "call-candidates"


def _decode(ffmpeg: str, src: Path, dest: Path, sr: int, channels: int = 2) -> None:
    # -t: never decode more than the limit (+1 s, to detect "too long"), so a
    # many-hour file cannot fill the disk before it is refused.
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-vn",
         "-t", str(int(MAX_CALL_SECONDS) + 1),
         "-ac", str(channels), "-ar", str(sr), "-sample_fmt", "s16", "-f", "wav", str(dest)],
        capture_output=True, timeout=FFMPEG_TIMEOUT_S * 4, check=False,
    )  # fmt: skip
    if result.returncode != 0 or not dest.is_file() or dest.stat().st_size <= 44:
        raise UploadRejected(400, "not_audio", "Could not read that file as audio.")


def _read_stereo(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        ch = w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
    return x.reshape(-1, ch) if ch > 1 else x


def _read_segment(path: Path, start_s: float, end_s: float, which: str) -> np.ndarray:
    """One stretch of the 48 kHz call, one channel — read from the file, so an
    hour-long call is never held in memory at full rate (audit 2026-12-14)."""
    with wave.open(str(path), "rb") as w:
        sr, ch = w.getframerate(), w.getnchannels()
        start = max(0, int(start_s * sr))
        w.setpos(min(start, w.getnframes()))
        raw = w.readframes(max(0, int(end_s * sr) - start))
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
    if ch == 1:
        return x
    x = x.reshape(-1, ch)
    if which == "left":
        return x[:, 0]
    if which == "right":
        return x[:, 1]
    return x.mean(axis=1)


def _group(segments: list[ce.Segment]) -> list[list[ce.Segment]]:
    """Consecutive owner segments joined into 5–20 s candidates."""
    groups: list[list[ce.Segment]] = []
    cur: list[ce.Segment] = []
    total = 0.0
    for seg in segments:
        if cur and total + GAP_S + seg.duration_s > MAX_CANDIDATE_S:
            groups.append(cur)
            cur, total = [], 0.0
        cur.append(seg)
        total += seg.duration_s + (GAP_S if len(cur) > 1 else 0.0)
    if cur:
        groups.append(cur)
    return [g for g in groups if sum(s.duration_s for s in g) >= MIN_CANDIDATE_S]


def process_call(
    ref_dir: Path, voice_id: str, data: bytes, embedders: Embedders, filename: str = ""
) -> dict[str, Any]:
    """Blocking: decode, extract, keep candidates. Raises UploadRejected."""
    check_filename(filename)
    if not data:
        raise UploadRejected(400, "empty_upload", "The uploaded file is empty.")
    if len(data) > MAX_CALL_BYTES:
        raise UploadRejected(413, "too_large", "The call recording is over 200 MB.")
    enrol_path = ClipStore(ref_dir).active_path(voice_id)
    if not enrol_path.is_file():
        raise UploadRejected(
            409,
            "needs_reference",
            "Record or upload a clean recording of your voice first: the call is "
            "matched against it to find which voice is yours.",
        )
    embed, enrol_fn = embedders
    ffmpeg, _ = _ffmpeg_paths()
    started = time.monotonic()
    # Everything from the call — including the other person — stays in this
    # temp folder and is deleted when we leave it.
    with tempfile.TemporaryDirectory(prefix="xploclone-call-") as tmp:
        src = Path(tmp) / "call"
        src.write_bytes(data)
        del data
        hi, lo = Path(tmp) / "hi.wav", Path(tmp) / "lo.wav"
        _decode(ffmpeg, src, hi, OUT_SR)
        _decode(ffmpeg, src, lo, ce.SR)
        src.unlink()
        x16 = _read_stereo(lo)
        seconds = len(x16) / ce.SR
        if seconds > MAX_CALL_SECONDS:
            raise UploadRejected(400, "too_long", "Calls up to 60 minutes are accepted.")
        # The enrolment goes through the same ffmpeg resampling as the call
        # (proper filtering; a plain interpolation aliased 8-24 kHz into it).
        enrol_lo = Path(tmp) / "enrol.wav"
        _decode(ffmpeg, enrol_path, enrol_lo, ce.SR, channels=1)
        enrol_audio, _ = read_wav(enrol_lo)
        enrol = enrol_fn(np.asarray(enrol_audio, dtype=np.float32))
        # Identical channels (a mono call stored as stereo) count as mono.
        if x16.ndim == 2 and np.allclose(x16[:, 0], x16[:, 1], atol=1e-4):
            x16 = x16[:, 0]
        result = ce.extract(x16, embed, enrol)
        del x16
        groups = sorted(
            _group(result.segments),
            key=lambda g: -float(np.mean([s.similarity for s in g])),
        )[:MAX_CANDIDATES]
        out = _dir(ref_dir, voice_id)
        if out.exists():
            shutil.rmtree(out)  # a new call replaces candidates not added
        out.mkdir(parents=True)
        made = []
        gap = np.zeros(int(GAP_S * OUT_SR), dtype=np.float32)
        for group in sorted(groups, key=lambda g: g[0].start_s):
            parts: list[np.ndarray] = []
            for seg in group:
                if parts:
                    parts.append(gap)
                parts.append(_read_segment(hi, seg.start_s, seg.end_s, result.channel))
            audio = np.concatenate(parts)
            cid = uuid.uuid4().hex[:12]
            write_wav(out / f"{cid}.wav", audio, OUT_SR)
            meta = {
                "id": cid,
                "duration_s": round(len(audio) / OUT_SR, 1),
                "from_s": group[0].start_s,
                "to_s": group[-1].end_s,
                "similarity": round(float(np.mean([s.similarity for s in group])), 3),
                "created": time.time(),
                # No file name: it can name the other person (audit 2026-12-14).
                "source": "call recording",
            }
            (out / f"{cid}.json").write_text(json.dumps(meta), encoding="utf-8")
            made.append(meta)
    return {
        "call_s": round(seconds, 1),
        "channel": result.channel,
        "speech_s": round(result.total_speech_s, 1),
        "yours_s": round(result.owner_speech_s, 1),
        "candidates": made,
        "notes": result.notes
        + ([] if made else ["no part of the call matched your recording clearly enough"]),
        "seconds": round(time.monotonic() - started, 1),
    }


def list_candidates(ref_dir: Path, voice_id: str) -> list[dict[str, Any]]:
    d = _dir(ref_dir, voice_id)
    if not d.is_dir():
        return []
    items = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))]
    return sorted(items, key=lambda m: m.get("from_s", 0))


def audio_path(ref_dir: Path, voice_id: str, cid: str) -> Path | None:
    if not cid.isalnum():
        return None
    p = _dir(ref_dir, voice_id) / f"{cid}.wav"
    return p if p.is_file() else None


def delete(ref_dir: Path, voice_id: str, cid: str) -> bool:
    p = audio_path(ref_dir, voice_id, cid)
    if p is None:
        return False
    p.unlink(missing_ok=True)
    p.with_suffix(".json").unlink(missing_ok=True)
    return True


def accept(ref_dir: Path, voice_id: str, cid: str, transcript: str = "") -> dict[str, Any]:
    """Add a candidate as a normal recording of the voice (owner's choice)."""
    p = audio_path(ref_dir, voice_id, cid)
    if p is None:
        raise KeyError(cid)
    meta = json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))
    tmp = new_temp_wav(ref_dir, voice_id)
    try:
        shutil.copyfile(p, tmp)
        name = f"call {time.strftime('%Y-%m-%d')} at {meta['from_s']:.0f} s"
        try:
            stored = ClipStore(ref_dir).add(voice_id, tmp, name, transcript)
        except ValueError as exc:
            raise UploadRejected(409, "too_many_clips", str(exc)) from exc
    finally:
        tmp.unlink(missing_ok=True)
    delete(ref_dir, voice_id, cid)
    return stored
