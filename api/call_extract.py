"""Your voice out of a call recording (Step 3b, 2026-12-14).

A recorded phone call has two people on it. This module finds the parts where
the VOICE'S OWNER speaks and returns them as candidate clips. Everything else —
the other person's speech — is discarded in memory and never written to disk.

Method (token-free, no gated model; spike results in docs/DIARISATION.md):
1. Stereo recordings with one person per channel: the channel that sounds
   most like the owner is used, the other channel is dropped.
2. Speech detection by energy (frames above the recording's own noise floor).
3. Every 2 s window of speech gets a speaker embedding (Chatterbox's own voice
   encoder, MIT, already downloaded with the English engine).
4. **Verification, not guessing:** each window is compared with the owner's
   EXISTING reference recording (enrolment). Two clusters are also formed so
   the "other" voice is known; a window counts as the owner's only when it is
   close to the enrolment (``min_similarity``) AND clearly closer to it than
   to the other voice (``min_margin``). Unsure = dropped.
5. Owner windows are merged into segments; short ones are dropped; long ones
   are split. Each segment is a candidate, never activated automatically.

Why verification: with clustering alone, nothing says WHICH cluster is the
owner. Here an owner without a recording yet gets a clear refusal.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

SR = 16000
FRAME_S = 0.03
WINDOW_S = 2.0
HOP_S = 0.5

# An embedder turns a list of 16 kHz float32 windows into L2-normalised
# embeddings, shape (N, D). Real one: chatterbox VoiceEncoder (make_embedder).
Embedder = Callable[[Sequence[np.ndarray]], np.ndarray]


@dataclass
class Settings:
    min_similarity: float = 0.75
    min_margin: float = 0.05
    min_segment_s: float = 1.5
    max_segment_s: float = 20.0
    merge_gap_s: float = 0.35
    # Each window decides only this much audio around its centre (s): speaker
    # turns fall inside windows, so a window's edges are not trusted.
    decide_s: float = 1.0
    speech_db_above_floor: float = 12.0


@dataclass
class Segment:
    start_s: float
    end_s: float
    similarity: float  # mean similarity to the owner's enrolment

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


@dataclass
class Result:
    segments: list[Segment]
    owner_speech_s: float
    total_speech_s: float
    channel: str  # "mono" | "left" | "right"
    windows: int
    windows_owner: int
    windows_unsure: int
    notes: list[str] = field(default_factory=list)


def _cos(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    a = a / (np.linalg.norm(a, axis=-1, keepdims=True) + 1e-9)
    b = b / (np.linalg.norm(b, axis=-1, keepdims=True) + 1e-9)
    return a @ b.T if b.ndim == 2 else a @ b


def speech_mask(x: np.ndarray, sr: int = SR, above_floor_db: float = 12.0) -> np.ndarray:
    """One bool per FRAME_S frame: speech or not (energy above the floor)."""
    n = int(sr * FRAME_S)
    frames = len(x) // n
    if frames == 0:
        return np.zeros(0, dtype=bool)
    rms = np.sqrt(np.mean(x[: frames * n].reshape(frames, n) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-9)
    floor = np.percentile(db, 10)
    # A call that is nearly all speech has no silence to measure a floor
    # from (the 10th percentile is then speech): cap the threshold 20 dB
    # under the loud end.
    threshold = min(floor + above_floor_db, np.percentile(db, 95) - 20.0)
    mask = (db > threshold) & (db > -55.0)
    # Fill pauses shorter than 0.3 s, drop blips shorter than 0.2 s.
    mask = _fill_runs(mask, value=False, max_len=int(0.3 / FRAME_S))
    return _fill_runs(mask, value=True, max_len=int(0.2 / FRAME_S))


def _fill_runs(mask: np.ndarray, value: bool, max_len: int) -> np.ndarray:
    out = mask.copy()
    i = 0
    while i < len(out):
        if out[i] == value:
            j = i
            while j < len(out) and out[j] == value:
                j += 1
            inner = i > 0 and j < len(out)  # only runs between the other value
            if (j - i) <= max_len and (inner or value):
                out[i:j] = not value
            i = j
        else:
            i += 1
    return out


def pick_channel(stereo: np.ndarray, embed: Embedder, enrol: np.ndarray) -> tuple[np.ndarray, str]:
    """Two-channel call recordings often have one person per side. Use the
    side that sounds like the owner; a near-identical pair is treated as mono."""
    left, right = stereo[:, 0], stereo[:, 1]
    if np.corrcoef(left, right)[0, 1] > 0.95:
        return (left + right) / 2, "mono"
    sims = []
    for ch in (left, right):
        mask = speech_mask(ch)
        speech = _frames_to_audio(ch, mask)
        sims.append(float(_cos(embed([speech[: SR * 30]])[0], enrol)) if len(speech) > SR else -1.0)
    return (left, "left") if sims[0] >= sims[1] else (right, "right")


def _frames_to_audio(x: np.ndarray, mask: np.ndarray) -> np.ndarray:
    n = int(SR * FRAME_S)
    parts = [x[i * n : (i + 1) * n] for i in np.flatnonzero(mask)]
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)


def extract(
    audio: np.ndarray, embed: Embedder, enrol: np.ndarray, settings: Settings | None = None
) -> Result:
    """``audio``: float32 at 16 kHz, mono (N,) or stereo (N, 2).
    ``enrol``: the owner's speaker embedding from their existing recording."""
    cfg = settings or Settings()
    notes: list[str] = []
    channel = "mono"
    if audio.ndim == 2:
        audio, channel = pick_channel(audio, embed, enrol)
        if channel != "mono":
            notes.append(f"stereo call: used the {channel} channel (the owner's side)")
    audio = np.asarray(audio, dtype=np.float32)
    mask = speech_mask(audio, above_floor_db=cfg.speech_db_above_floor)
    win, hop, frame = int(WINDOW_S * SR), int(HOP_S * SR), int(FRAME_S * SR)
    starts = (
        [
            s
            for s in range(0, max(0, len(audio) - win) + 1, hop)
            if mask[s // frame : (s + win) // frame].mean() >= 0.6
        ]
        if len(mask)
        else []
    )
    total_speech = float(mask.sum() * FRAME_S)
    if not starts:
        return Result([], 0.0, total_speech, channel, 0, 0, 0, [*notes, "no speech found"])
    embs = embed([audio[s : s + win] for s in starts])
    s_owner = _cos(embs, enrol)
    other = _other_centroid(embs, s_owner)
    margin = s_owner - (_cos(embs, other) if other is not None else 0.0)
    keep = (s_owner >= cfg.min_similarity) & (margin >= cfg.min_margin)
    unsure = int(((s_owner >= cfg.min_similarity) & ~keep).sum())
    # Each window decides only its centre hop (speaker turns fall inside windows).
    owner = np.zeros(len(mask), dtype=bool)
    sims = np.zeros(len(mask), dtype=np.float32)
    for s, k, sim in zip(starts, keep, s_owner, strict=True):
        half = int(cfg.decide_s * SR) // 2
        c0 = (s + win // 2 - half) // frame
        c1 = (s + win // 2 + half) // frame
        if k:
            owner[c0:c1] = True
            sims[c0:c1] = sim
    owner &= mask
    owner = _fill_runs(owner, value=False, max_len=int(cfg.merge_gap_s / FRAME_S))
    owner &= _dilate(mask, 2)
    segments = _segments(owner, sims, cfg)
    owner_speech = float((owner & mask).sum() * FRAME_S)
    return Result(
        segments, owner_speech, total_speech, channel, len(starts), int(keep.sum()), unsure, notes
    )


def _dilate(mask: np.ndarray, n: int) -> np.ndarray:
    out = mask.copy()
    for k in range(1, n + 1):
        out[k:] |= mask[:-k]
        out[:-k] |= mask[k:]
    return out


def _other_centroid(embs: np.ndarray, s_owner: np.ndarray) -> np.ndarray | None:
    """The other voice: the cluster farther from the owner (2-means, cosine)."""
    if len(embs) < 4:
        return None
    a, b = embs[int(np.argmax(s_owner))], embs[int(np.argmin(s_owner))]
    for _ in range(20):
        to_a = _cos(embs, a) >= _cos(embs, b)
        if to_a.all() or (~to_a).all():
            return None
        a, b = embs[to_a].mean(axis=0), embs[~to_a].mean(axis=0)
    return b if float(_cos(a, b)) < 0.95 else None  # one voice only: no "other"


def _segments(owner: np.ndarray, sims: np.ndarray, cfg: Settings) -> list[Segment]:
    segs: list[Segment] = []
    i = 0
    while i < len(owner):
        if not owner[i]:
            i += 1
            continue
        j = i
        while j < len(owner) and owner[j]:
            j += 1
        start, end = i * FRAME_S, j * FRAME_S
        sim = float(sims[i:j][sims[i:j] > 0].mean()) if (sims[i:j] > 0).any() else 0.0
        while end - start >= cfg.min_segment_s:
            cut = min(end, start + cfg.max_segment_s)
            if cut - start >= cfg.min_segment_s:
                segs.append(Segment(round(start, 2), round(cut, 2), round(sim, 3)))
            start = cut
        i = j
    return segs


def make_embedder(ve: object) -> tuple[Embedder, Callable[[np.ndarray], np.ndarray]]:
    """The real embedder: Chatterbox's VoiceEncoder (needs torch + chatterbox,
    i.e. the API image). ``ve``: a loaded VoiceEncoder, or the path of its
    ``ve.safetensors``. Returns (window embedder, enrolment embedder)."""
    import torch

    if isinstance(ve, str):
        from chatterbox.models.voice_encoder import VoiceEncoder
        from safetensors.torch import load_file

        model = VoiceEncoder()
        model.load_state_dict(load_file(ve))
        model.eval()
        ve = model
    encoder: Any = ve

    def windows(chunks: Sequence[np.ndarray]) -> np.ndarray:
        with torch.inference_mode():
            out = encoder.embeds_from_wavs(list(chunks), SR, trim_top_db=None, batch_size=64)
        return np.asarray(out, dtype=np.float32)

    def enrol(x: np.ndarray) -> np.ndarray:
        speech = _frames_to_audio(x, speech_mask(x))
        with torch.inference_mode():
            out = encoder.embeds_from_wavs([speech], SR, as_spk=True, trim_top_db=None)
        return np.asarray(out, dtype=np.float32)

    return windows, enrol
