"""Several recordings per voice; the best material becomes the reference.

Why (2026-12-02, owner: "given audio can improve by uploading multiple
audio"): Chatterbox only uses the FIRST 10 s of the reference for the voice
(S3Gen, ``DEC_COND_LEN``) and the first 15 s for its prompt tokens
(``ENC_COND_LEN``) — verified in the pinned chatterbox code. Anything after
15 s is ignored, and silence or noise at the start goes straight into the
clone. So with several recordings, the reference is built from the best
15-second window of clean, continuous speech across all of them, starting
on speech. Urdu (OmniVoice) needs the typed transcript of exactly the audio
it gets, so there the best WHOLE clip is chosen instead of a window.

Layout under the reference folder (bind mount, private):
    <voice>/clips/<clip_id>.wav + <clip_id>.json   uploaded recordings (48 kHz mono)
    <voice>/selection.json                         auto | pinned + what is active
    <voice>.wav (+ <voice>.txt for Urdu)            the ACTIVE reference the engines read

Scores are heuristics (speech share, signal-to-noise, clipping, long pauses),
not a measure of how much a clip sounds like the owner. The owner can pin a
specific clip at any time.

No silent voice change (audit ND-P1, 2026-12-07): the score measures
cleanliness, not identity, so a cleaner clip with different prosody must not
quietly become the voice. In "auto" mode the active clip stays until the
owner accepts a change: a better-scoring new clip is offered as
``suggested`` (Voices page: "Use it"), the first clip of a voice — or a
replacement for a deleted active clip — is chosen automatically, and every
change is logged with the clip ids and kept in ``previous_active``.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
import uuid
import wave
from pathlib import Path
from typing import Any

import numpy as np

from .logging_config import logger
from .voices import is_urdu

SAMPLE_RATE = 48_000
FRAME_S = 0.02
WINDOW_S = 15.0  # Chatterbox prompt tokens use 15 s; the decoder uses the first 10 s
MIN_ACTIVE_S = 6.0  # Chatterbox asserts the prompt is longer than 5 s
# Never trim a short clip below what the voice decoder reads (10 s). Measured
# 2026-12-02 (synthetic voice, 3 takes each): trimming 4 s of leading noise
# off a 10.9 s clip left 6.2 s and similarity did NOT improve (0.42 vs 0.46 mean)
# — the lost length cost more than the noise did.
KEEP_AT_LEAST_S = 10.0
STEP_S = 0.5
MAX_CLIPS = 10
FADE_S = 0.02
KEEP_PREVIOUS = 5  # active-clip history kept in selection.json
_LOCK = threading.Lock()


# ── audio helpers ───────────────────────────────────────────────────────────


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
        channels, width = w.getnchannels(), w.getsampwidth()
    if width != 2:
        raise ValueError("expected 16-bit PCM")
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, sr


def write_wav(path: Path, samples: np.ndarray, sr: int) -> None:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    tmp = path.with_name(f".{path.name}.tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)
    tmp.chmod(0o644)
    os.replace(tmp, path)  # atomic: an engine never reads a half-written file


# ── scoring ─────────────────────────────────────────────────────────────────


def analyse(samples: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray, float, float]:
    """Per 20 ms frame: level (dBFS) and clipped-sample share; plus the
    clip's speech threshold and noise floor (computed once per clip)."""
    n = max(1, int(sr * FRAME_S))
    usable = len(samples) // n * n
    if usable == 0:
        return np.array([-120.0]), np.array([0.0]), 0.0, -120.0
    frames = samples[:usable].reshape(-1, n)
    db = 20.0 * np.log10(np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1)) + 1e-9)
    clipped = np.mean(np.abs(frames) >= 0.98, axis=1)
    noise_db = float(np.percentile(db, 10))
    threshold = max(noise_db + 10.0, -45.0)
    return db, clipped, threshold, noise_db


def _longest_run(mask: np.ndarray) -> int:
    best = run = 0
    for v in mask:
        run = run + 1 if v else 0
        best = max(best, run)
    return best


def _score(
    db: np.ndarray, clipped: np.ndarray, threshold: float, noise_db: float
) -> dict[str, float]:
    speech = db > threshold
    speech_ratio = float(speech.mean()) if len(speech) else 0.0
    speech_db = float(np.median(db[speech])) if speech.any() else noise_db
    snr_db = max(0.0, speech_db - noise_db)
    clipped_share = float(clipped.mean()) if len(clipped) else 0.0
    longest_gap_s = _longest_run(~speech) * FRAME_S
    duration = len(db) * FRAME_S
    quality = (
        100.0
        * speech_ratio
        * min(1.0, snr_db / 30.0)
        * max(0.0, 1.0 - 50.0 * clipped_share)
        * max(0.0, 1.0 - max(0.0, longest_gap_s - 1.0) / 2.0)
        * min(1.0, duration / WINDOW_S) ** 0.5
    )
    return {
        "quality": round(quality, 1),
        "speech_ratio": round(speech_ratio, 3),
        "snr_db": round(snr_db, 1),
        "clipped_pct": round(100.0 * clipped_share, 2),
        "longest_pause_s": round(longest_gap_s, 2),
        "duration_s": round(duration, 2),
    }


def score_segment(samples: np.ndarray, sr: int) -> dict[str, float]:
    """0-100 quality heuristic: speech share x signal-to-noise x no clipping
    x no long pauses x enough length (up to WINDOW_S)."""
    return _score(*analyse(samples, sr))


def best_window(samples: np.ndarray, sr: int) -> tuple[int, int, dict[str, float]]:
    """Best WINDOW_S stretch (start, end in samples, score), starting on speech."""
    db, clipped, threshold, noise_db = analyse(samples, sr)
    speech = db > threshold
    frame_n = max(1, int(sr * FRAME_S))
    nf, win = len(db), int(WINDOW_S / FRAME_S)
    lead = int(2.0 / FRAME_S)  # look up to 2 s ahead for the first word
    min_frames = int(MIN_ACTIVE_S / FRAME_S)

    def snap(nominal: int, look: int = lead) -> int:
        hits = np.flatnonzero(speech[nominal : nominal + look])
        return nominal + max(0, int(hits[0]) - 2) if len(hits) else nominal

    if nf <= win:
        # A clip shorter than the window has one candidate: skip leading
        # non-speech wherever the first word is, but only while at least
        # KEEP_AT_LEAST_S remain (see the measurement above).
        keep = int(KEEP_AT_LEAST_S / FRAME_S)
        start = snap(0, look=max(0, nf - keep)) if nf > keep else 0
        if nf - start < keep:
            start = 0
        score = _score(db[start:], clipped[start:], threshold, noise_db)
        return start * frame_n, len(samples), score

    candidates = range(0, nf - win + 1, int(STEP_S / FRAME_S))
    best: tuple[int, int, dict[str, float]] | None = None
    for nominal in candidates:
        start = snap(nominal)
        if nf - start < min_frames:
            start = max(0, nf - max(min_frames, win))
        end = min(nf, start + win)
        score = _score(db[start:end], clipped[start:end], threshold, noise_db)
        if best is None or score["quality"] > best[2]["quality"]:
            best = (start, end, score)
    assert best is not None
    start_f, end_f, score = best
    end_sample = len(samples) if end_f >= nf else end_f * frame_n
    return start_f * frame_n, end_sample, score


def _fade(samples: np.ndarray, sr: int) -> np.ndarray:
    out = samples.copy()
    n = min(len(out) // 2, int(FADE_S * sr))
    if n > 0:
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
        out[:n] *= ramp
        out[-n:] *= ramp[::-1]
    return out


# ── store ───────────────────────────────────────────────────────────────────


class ClipStore:
    def __init__(self, ref_dir: Path) -> None:
        self.ref_dir = Path(ref_dir)

    def _voice_dir(self, voice_id: str) -> Path:
        return self.ref_dir / voice_id

    def _clips_dir(self, voice_id: str) -> Path:
        return self._voice_dir(voice_id) / "clips"

    def _selection_path(self, voice_id: str) -> Path:
        return self._voice_dir(voice_id) / "selection.json"

    def active_path(self, voice_id: str) -> Path:
        return self.ref_dir / f"{voice_id}.wav"

    def clip_audio_path(self, voice_id: str, clip_id: str) -> Path | None:
        if not clip_id.isalnum():
            return None
        path = self._clips_dir(voice_id) / f"{clip_id}.wav"
        return path if path.is_file() else None

    def _ensure_dirs(self, voice_id: str) -> None:
        self._clips_dir(voice_id).mkdir(parents=True, exist_ok=True)

    def _migrate(self, voice_id: str) -> None:
        """A reference from before multi-clip becomes the first clip."""
        clips = self._clips_dir(voice_id)
        active = self.active_path(voice_id)
        if active.is_file() and (not clips.is_dir() or not any(clips.glob("*.json"))):
            transcript = ""
            txt = self.ref_dir / f"{voice_id}.txt"
            if is_urdu(voice_id) and txt.is_file():
                transcript = txt.read_text(encoding="utf-8").strip()
            self._ensure_dirs(voice_id)
            tmp = clips / ".import.wav"
            shutil.copyfile(active, tmp)
            self._add(voice_id, tmp, "existing reference", transcript)
            self._rebuild(voice_id)  # record it as active (its best window)

    def list(self, voice_id: str) -> dict[str, Any]:
        with _LOCK:
            self._migrate(voice_id)
            return self._list(voice_id)

    def _list(self, voice_id: str) -> dict[str, Any]:
        clips = []
        d = self._clips_dir(voice_id)
        if d.is_dir():
            for meta in d.glob("*.json"):
                try:
                    clips.append(json.loads(meta.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
        clips.sort(key=lambda c: c.get("uploaded_at", 0))
        return {"voice_id": voice_id, "clips": clips, "selection": self._selection(voice_id)}

    def _selection(self, voice_id: str) -> dict[str, Any]:
        try:
            sel: dict[str, Any] = json.loads(self._selection_path(voice_id).read_text("utf-8"))
            return sel
        except (OSError, ValueError):
            return {"mode": "auto", "pinned": None, "active": None}

    def active_clip_id(self, voice_id: str) -> str | None:
        """Cheap: read selection.json only (no listing, no migration) — the
        hot path of every generation (audit ND-P2-3)."""
        active = self._selection(voice_id).get("active") or {}
        clip = active.get("clip")
        return str(clip) if clip else None

    def _add(
        self, voice_id: str, wav_path: Path, original_name: str, transcript: str
    ) -> dict[str, Any]:
        samples, sr = read_wav(wav_path)
        urdu = is_urdu(voice_id)
        if urdu:
            start, end, score = 0, len(samples), score_segment(samples, sr)
        else:
            start, end, score = best_window(samples, sr)
        clip_id = uuid.uuid4().hex[:12]
        dest = self._clips_dir(voice_id) / f"{clip_id}.wav"
        os.replace(wav_path, dest)
        dest.chmod(0o644)
        meta = {
            "id": clip_id,
            "original_name": original_name[:120],
            "uploaded_at": time.time(),
            "duration_s": round(len(samples) / sr, 2),
            "best_start_s": round(start / sr, 2),
            "best_end_s": round(end / sr, 2),
            "score": score,
            "transcript": transcript if urdu else "",
        }
        meta_path = self._clips_dir(voice_id) / f"{clip_id}.json"
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        meta_path.chmod(0o644)
        return meta

    def add(
        self, voice_id: str, wav_path: Path, original_name: str, transcript: str = ""
    ) -> dict[str, Any]:
        """Store a converted 48 kHz mono WAV as a new clip and rebuild."""
        with _LOCK:
            self._migrate(voice_id)
            self._ensure_dirs(voice_id)
            existing = list(self._clips_dir(voice_id).glob("*.json"))
            if len(existing) >= MAX_CLIPS:
                raise ValueError(
                    f"A voice keeps at most {MAX_CLIPS} recordings — delete one first."
                )
            meta = self._add(voice_id, wav_path, original_name, transcript)
            self._rebuild(voice_id, reason="recording added")
            return {"clip": meta, **self._list(voice_id)}

    def delete(self, voice_id: str, clip_id: str) -> dict[str, Any]:
        with _LOCK:
            path = self.clip_audio_path(voice_id, clip_id)
            if path is None:
                raise KeyError(clip_id)
            path.unlink(missing_ok=True)
            (path.with_suffix(".json")).unlink(missing_ok=True)
            sel = self._selection(voice_id)
            if sel.get("pinned") == clip_id:
                sel.update(mode="auto", pinned=None)
                self._write_selection(voice_id, sel)
            self._rebuild(voice_id, reason="recording deleted")
            return self._list(voice_id)

    def select(self, voice_id: str, mode: str, clip_id: str | None = None) -> dict[str, Any]:
        """auto / pinned, or ``accept``: switch to the suggested (or given)
        clip — the owner's explicit approval of a voice change."""
        with _LOCK:
            self._migrate(voice_id)
            sel = self._selection(voice_id)
            if mode == "pinned":
                if not clip_id or self.clip_audio_path(voice_id, clip_id) is None:
                    raise KeyError(clip_id or "")
                sel.update(mode="pinned", pinned=clip_id)
                self._write_selection(voice_id, sel)
                self._rebuild(voice_id, reason="pinned by owner")
            elif mode == "accept":
                target = clip_id or (sel.get("suggested") or {}).get("clip")
                if not target or self.clip_audio_path(voice_id, target) is None:
                    raise KeyError(target or "")
                sel.update(mode="auto", pinned=None)
                self._write_selection(voice_id, sel)
                self._rebuild(voice_id, accept=target, reason="accepted by owner")
            elif mode == "auto":
                sel.update(mode="auto", pinned=None)
                self._write_selection(voice_id, sel)
                self._rebuild(voice_id, reason="back to automatic")
            else:
                raise ValueError("mode must be auto, pinned or accept")
            return self._list(voice_id)

    def activate(self, voice_id: str, clip_id: str, reason: str) -> dict[str, Any]:
        """Make a clip active by an explicit owner action (e.g. the Record
        page's "Use my takes as the voice")."""
        with _LOCK:
            sel = self._selection(voice_id)
            sel.update(mode="auto", pinned=None)
            self._write_selection(voice_id, sel)
            self._rebuild(voice_id, accept=clip_id, reason=reason)
            return self._list(voice_id)

    def _write_selection(self, voice_id: str, sel: dict[str, Any]) -> None:
        self._ensure_dirs(voice_id)
        path = self._selection_path(voice_id)
        path.write_text(json.dumps(sel, ensure_ascii=False), encoding="utf-8")
        path.chmod(0o644)

    def _rebuild(self, voice_id: str, accept: str | None = None, reason: str = "") -> None:
        """Write the active reference. Never switches to a different clip on
        its own (ND-P1): the active clip changes only when it is the first
        one, its clip was deleted, the owner pinned / accepted a clip, or the
        mode changed by the owner. A better-scoring clip is only suggested."""
        clips = self._list(voice_id)["clips"]
        sel = self._selection(voice_id)
        active = self.active_path(voice_id)
        txt = self.ref_dir / f"{voice_id}.txt"
        previous = (sel.get("active") or {}).get("clip")
        if not clips:
            active.unlink(missing_ok=True)
            txt.unlink(missing_ok=True)
            sel.update(mode="auto", pinned=None, active=None, suggested=None)
            self._remember(sel, previous)
            self._write_selection(voice_id, sel)
            if previous:
                self._log_change(voice_id, previous, None, None, reason or "no recordings left")
            return
        by_id = {c["id"]: c for c in clips}
        best = max(clips, key=lambda c: c["score"]["quality"])
        chosen = None
        why = reason
        if sel.get("mode") == "pinned":
            chosen = by_id.get(sel.get("pinned") or "")
        if chosen is None and accept:
            chosen = by_id.get(accept)
        if chosen is None:
            if sel.get("mode") == "pinned":  # the pinned clip is gone
                sel.update(mode="auto", pinned=None)
            keep = by_id.get(previous or "")
            if keep is not None and reason not in ("back to automatic",):
                chosen = keep  # stay: no silent switch to a "cleaner" clip
            else:
                chosen = best
                why = why or ("first recording" if not previous else "active recording removed")
        # Offer (never apply) a better-scoring clip.
        if best["id"] != chosen["id"] and best["score"]["quality"] > chosen["score"]["quality"]:
            sel["suggested"] = {
                "clip": best["id"],
                "quality": best["score"]["quality"],
                "active_quality": chosen["score"]["quality"],
            }
        else:
            sel["suggested"] = None
        samples, sr = read_wav(self._clips_dir(voice_id) / f"{chosen['id']}.wav")
        start = int(chosen["best_start_s"] * sr)
        end = int(chosen["best_end_s"] * sr)
        write_wav(active, _fade(samples[start:end], sr), sr)
        if is_urdu(voice_id):
            tmp = txt.with_name(f".{txt.name}.tmp")
            tmp.write_text(chosen.get("transcript", "") + "\n", encoding="utf-8")
            tmp.chmod(0o644)
            os.replace(tmp, txt)
        sel["active"] = {
            "clip": chosen["id"],
            "start_s": chosen["best_start_s"],
            "end_s": chosen["best_end_s"],
            "quality": chosen["score"]["quality"],
            "since": time.time(),
        }
        if previous != chosen["id"]:
            self._remember(sel, previous)
            old_q = (by_id.get(previous or "") or {}).get("score", {}).get("quality")
            self._log_change(
                voice_id, previous, chosen["id"], chosen["score"]["quality"], why, old_q
            )
        self._write_selection(voice_id, sel)

    @staticmethod
    def _remember(sel: dict[str, Any], previous: str | None) -> None:
        if not previous:
            return
        history = [p for p in (sel.get("previous_active") or []) if p.get("clip") != previous]
        history.insert(0, {"clip": previous, "until": time.time()})
        sel["previous_active"] = history[:KEEP_PREVIOUS]

    @staticmethod
    def _log_change(
        voice_id: str,
        old: str | None,
        new: str | None,
        quality: float | None,
        reason: str,
        old_quality: float | None = None,
    ) -> None:
        logger.info(
            "voice reference changed",
            extra={
                "fields": {
                    "voice_id": voice_id,
                    "from_clip": old,
                    "to_clip": new,
                    "from_quality": old_quality,
                    "to_quality": quality,
                    "reason": reason,
                }
            },
        )


def new_temp_wav(ref_dir: Path, voice_id: str) -> Path:
    """A temp path inside the voice's clip folder (same filesystem: atomic moves)."""
    d = Path(ref_dir) / voice_id / "clips"
    d.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".upload-", suffix=".wav", dir=d)
    os.close(fd)
    return Path(name)
