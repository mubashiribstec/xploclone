"""Record page: read prompts into the microphone, one take per prompt (2026-12-03).

Owner request: "train the model by talking directly — give me wording that
covers every sound, so it can record my voice and use it".

What this does, honestly:
- Serves the prompts for the voice's language (``api/prompts/<variant>.json``,
  built from ``docs/recording-scripts/`` by ``scripts/record/build_prompts.py``;
  together they cover every English sound / Urdu letter and aspirate).
- Stores one take per prompt (re-recording replaces it), converted to 48 kHz
  mono WAV, with quality checks the speaker sees at once (too quiet, clipped,
  noisy, too short) and the exact transcript.
- The FIRST prompt is the spoken consent statement. Until it is recorded, a
  new voice cannot be used (``api/access.py``).
- "Use my takes as the voice": the zero-shot engines read ~15 s of
  reference, so the best sentence takes are joined into one clip (Urdu: up to
  18 s, with the joined transcript) and added to the voice's recordings —
  that is what makes the recordings change the voice NOW.
- Export: every take + ``metadata.csv`` (LJSpeech layout: id|text|text) as a
  zip — the training set for a fine-tune later. Fine-tuning itself needs a
  GPU and is NOT done here.

Layout: ``<ref_dir>/<voice>/takes/<prompt_id>.wav`` + ``takes.json``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from .reference_library import ClipStore, new_temp_wav, read_wav, score_segment, write_wav
from .reference_upload import UploadRejected, convert_audio
from .voices import Voice

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
PROMPT_ID_RE = re.compile(r"^[A-Za-z0-9-]{3,40}$")
MAX_TAKE_BYTES = 40 * 1024 * 1024  # a 5-minute WAV at 48 kHz/16-bit is ~29 MB
GAP_S = 0.25
# Urdu: OmniVoice re-reads the whole clip at every step, so its length sets
# speed and RAM (measured 2026-12-03, 2 vCPUs: 14 s clip 5.9 GB / 358 s,
# 6.6 s clip 3.6 GB / 213 s, but similarity 0.78 -> 0.61). 12 s balances them.
REFERENCE_TARGET_S = {"en-us": 20.0, "en-gb": 20.0, "ur": 12.0}
_LOCK = threading.Lock()

CONSENT_TEXT = {
    "en": (
        "My name is {name}. I am recording my own voice for XploClone, and I agree "
        "that it can be cloned for testing in this project. On my request it will be "
        "deleted at any time."
    ),
    # Gender-neutral wording on purpose (Urdu verbs agree with the speaker).
    "ur": (
        "میرا نام {name} ہے۔ یہ میری اپنی آواز ہے، اور میری رضامندی ہے کہ اسے اس "
        "پروجیکٹ میں جانچ کے لیے کلون کیا جائے۔ میری درخواست پر اسے کسی بھی وقت حذف کر دیا جائے گا۔"
    ),
}
CONSENT_ROMAN = (
    "Mera naam {name} hai. Yeh meri apni awaaz hai, aur meri razamandi hai ke ise is project "
    "mein jaanch ke liye clone kiya jaaye. Meri darkhwast par ise kisi bhi waqt hazf kar diya "
    "jaaye ga."
)


@lru_cache(maxsize=8)
def _variant_prompts(variant: str) -> tuple[dict[str, Any], ...]:
    data = json.loads((PROMPTS_DIR / f"{variant}.json").read_text(encoding="utf-8"))
    return tuple(data["prompts"])


def consent_prompt(voice: Voice) -> dict[str, Any]:
    lang = "ur" if voice.variant == "ur" else "en"
    text = CONSENT_TEXT[lang].format(name=voice.person)
    p: dict[str, Any] = {
        "id": f"{voice.variant}-consent",
        "section": "Consent (record first)",
        "kind": "sentence",
        "text": text,
        "transcript": text,
        "note": "Say it in your own words if you prefer, but say your name and that you agree.",
        "max_seconds": 45,
        "consent": True,
    }
    if lang == "ur":
        p["roman"] = CONSENT_ROMAN.format(name=voice.person)
    return p


def prompts_for(voice: Voice) -> list[dict[str, Any]]:
    """Consent first, then the sentences, then the sustained vowels.

    The scripts put the vowel baseline first; on the Record page it comes
    last (2026-12-03, found in the end-to-end test): nine held vowels
    before any sentence meant a new voice could not be built from the
    first takes. The baseline only has to be in the same session, same
    mic and gain — which a Record-page session is."""
    prompts = _variant_prompts(voice.variant)
    vowels = [p for p in prompts if p["kind"] == "vowel"]
    rest = [p for p in prompts if p["kind"] != "vowel"]
    return [consent_prompt(voice), *rest, *vowels]


def find_prompt(voice: Voice, prompt_id: str) -> dict[str, Any] | None:
    return next((p for p in prompts_for(voice) if p["id"] == prompt_id), None)


def _dir(ref_dir: Path, voice_id: str) -> Path:
    return Path(ref_dir) / voice_id / "takes"


def _index_path(ref_dir: Path, voice_id: str) -> Path:
    return _dir(ref_dir, voice_id) / "takes.json"


def load_index(ref_dir: Path, voice_id: str) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(_index_path(ref_dir, voice_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_index(ref_dir: Path, voice_id: str, index: dict[str, dict[str, Any]]) -> None:
    path = _index_path(ref_dir, voice_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".takes.json.tmp")
    tmp.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, path)


def take_path(ref_dir: Path, voice_id: str, prompt_id: str) -> Path | None:
    if not PROMPT_ID_RE.match(prompt_id):
        return None
    path = _dir(ref_dir, voice_id) / f"{prompt_id}.wav"
    return path if path.is_file() else None


def quality_warnings(score: dict[str, float], seconds: float, kind: str) -> list[str]:
    """Plain-language problems the speaker can fix right away (heuristics)."""
    warn = []
    min_s = 1.5 if kind == "vowel" else 1.0
    if seconds < min_s:
        warn.append("Very short — did the recording catch the whole sentence?")
    if score["speech_ratio"] < 0.25:
        warn.append("Mostly silence — speak closer to the microphone.")
    if score["clipped_pct"] > 0.2:
        warn.append("Too loud: the sound is clipping. Move back a little or lower the mic gain.")
    if score["snr_db"] < 15:
        warn.append("Background noise is high. A quieter room makes a cleaner voice.")
    if kind != "long" and score["longest_pause_s"] > 2.5:
        warn.append("Long pause inside the take. Trim or record it again in one go.")
    return warn


def save_take(ref_dir: Path, voice: Voice, prompt: dict[str, Any], data: bytes) -> dict[str, Any]:
    if not data:
        raise UploadRejected(400, "empty_upload", "The recording is empty.")
    if len(data) > MAX_TAKE_BYTES:
        raise UploadRejected(413, "too_large", "The recording is too large.")
    tmp = new_temp_wav(ref_dir, voice.voice_id)
    try:
        seconds = convert_audio(data, tmp)
        if seconds > float(prompt.get("max_seconds", 45)) + 5:
            raise UploadRejected(
                400, "too_long", f"This prompt takes at most {prompt['max_seconds']} s."
            )
        samples, sr = read_wav(tmp)
        score = score_segment(samples, sr)
        dest_dir = _dir(ref_dir, voice.voice_id)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{prompt['id']}.wav"
        os.replace(tmp, dest)
        dest.chmod(0o600)
    finally:
        tmp.unlink(missing_ok=True)
    meta = {
        "prompt_id": prompt["id"],
        "kind": prompt.get("kind", "sentence"),
        "transcript": prompt.get("transcript", ""),
        "duration_s": round(seconds, 2),
        "score": score,
        "warnings": quality_warnings(score, seconds, prompt.get("kind", "sentence")),
        "recorded_at": time.time(),
    }
    with _LOCK:
        index = load_index(ref_dir, voice.voice_id)
        index[prompt["id"]] = meta
        _save_index(ref_dir, voice.voice_id, index)
    return meta


def delete_take(ref_dir: Path, voice_id: str, prompt_id: str) -> None:
    path = take_path(ref_dir, voice_id, prompt_id)
    if path is None:
        raise KeyError(prompt_id)
    path.unlink(missing_ok=True)
    with _LOCK:
        index = load_index(ref_dir, voice_id)
        index.pop(prompt_id, None)
        _save_index(ref_dir, voice_id, index)


def summary(ref_dir: Path, voice: Voice) -> dict[str, Any]:
    prompts = prompts_for(voice)
    index = load_index(ref_dir, voice.voice_id)
    done = [p for p in prompts if p["id"] in index]
    seconds = sum(float(index[p["id"]]["duration_s"]) for p in done)
    return {
        "voice_id": voice.voice_id,
        "prompts_total": len(prompts),
        "prompts_recorded": len(done),
        "recorded_seconds": round(seconds, 1),
        "target_seconds": 20 * 60,
        "consent": voice.has_consent,
        "with_warnings": sum(1 for p in done if index[p["id"]].get("warnings")),
    }


def build_reference(ref_dir: Path, voice: Voice) -> dict[str, Any]:
    """Join the cleanest sentence takes into one reference clip and add it
    to the voice's recordings (the engines read ~15 s; see module doc)."""
    index = load_index(ref_dir, voice.voice_id)
    candidates = [
        m
        for pid, m in index.items()
        if m.get("kind") == "sentence"
        and not m.get("warnings")
        and take_path(ref_dir, voice.voice_id, pid) is not None
        and not pid.endswith("-consent")
    ]
    candidates.sort(key=lambda m: m["score"]["quality"], reverse=True)
    target = REFERENCE_TARGET_S.get(voice.variant, 20.0)
    chosen: list[dict[str, Any]] = []
    total = 0.0
    for m in candidates:
        if total + m["duration_s"] > target and chosen:
            continue
        chosen.append(m)
        total += m["duration_s"] + GAP_S
        if total >= target - 1.0:
            break
    if total < 6.0:
        raise UploadRejected(
            409,
            "not_enough_takes",
            "Record a few more sentences without warnings first (about 10 s in total).",
        )
    parts: list[np.ndarray] = []
    texts: list[str] = []
    sr_out = 48_000
    for m in chosen:
        path = take_path(ref_dir, voice.voice_id, m["prompt_id"])
        assert path is not None
        samples, sr = read_wav(path)
        sr_out = sr
        parts += [samples, np.zeros(int(sr * GAP_S), dtype=samples.dtype)]
        texts.append(m["transcript"])
    joined = np.concatenate(parts[:-1])
    tmp = new_temp_wav(ref_dir, voice.voice_id)
    try:
        write_wav(tmp, joined, sr_out)
        store = ClipStore(Path(ref_dir))
        added = store.add(
            voice.voice_id,
            tmp,
            f"Record page ({len(chosen)} takes)",
            " ".join(texts) if voice.variant == "ur" else "",
        )
        # The owner clicked "Use my takes as the voice": an explicit change.
        stored = {
            "clip": added["clip"],
            **store.activate(voice.voice_id, added["clip"]["id"], "Record page: use my takes"),
        }
    except ValueError as exc:
        raise UploadRejected(409, "too_many_clips", str(exc)) from exc
    finally:
        tmp.unlink(missing_ok=True)
    return {"takes_used": [m["prompt_id"] for m in chosen], "seconds": round(total, 1), **stored}


def export_zip(ref_dir: Path, voice: Voice) -> Path:
    """Zip of every take + metadata.csv (LJSpeech layout) + manifest.json.
    The caller deletes the file after sending it."""
    index = load_index(ref_dir, voice.voice_id)
    fd, name = tempfile.mkstemp(prefix=".export-", suffix=".zip", dir=_dir(ref_dir, voice.voice_id))
    os.close(fd)
    out = Path(name)
    rows, manifest = [], []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for pid, m in sorted(index.items()):
            path = take_path(ref_dir, voice.voice_id, pid)
            if path is None:
                continue
            zf.write(path, f"wavs/{pid}.wav")
            text = " ".join(str(m.get("transcript", "")).split()).replace("|", " ")
            rows.append(f"{pid}|{text}|{text}")
            manifest.append(m)
        zf.writestr("metadata.csv", "\n".join(rows) + "\n")
        info = {
            "voice_id": voice.voice_id,
            "person": voice.person,
            "variant": voice.variant,
            "format": "48 kHz mono 16-bit WAV, LJSpeech-style metadata.csv",
            "exported_at": time.time(),
            "takes": manifest,
        }
        zf.writestr("manifest.json", json.dumps(info, ensure_ascii=False, indent=1))
    return out
