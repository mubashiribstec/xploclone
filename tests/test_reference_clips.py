"""Several recordings per voice; the best material becomes the reference."""

from __future__ import annotations

import io
import shutil
import wave
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pytest

from api.engine import REGISTRY
from api.reference_library import read_wav
from tests.conftest import AUTH

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
OWN = {**AUTH, "X-Own-Voice-Confirmed": "true", "Content-Type": "audio/wav"}
SR = 48_000


def _wav(samples: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def _speechlike(seconds: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    env = (0.5 + 0.5 * np.sin(2 * np.pi * 4 * t)) ** 2
    return (0.3 * env * rng.standard_normal(len(t))).astype(np.float32)


def _noisy(seconds: float) -> np.ndarray:
    rng = np.random.default_rng(9)
    return _speechlike(seconds, 1) + (0.12 * rng.standard_normal(int(seconds * SR))).astype(
        np.float32
    )


@pytest.fixture()
def ref_dir(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    d = tmp_path / "reference"
    d.mkdir()
    monkeypatch.setattr(REGISTRY, "ref_dir", d)
    return d


def _upload(client, voice: str, samples: np.ndarray, name: str, transcript: str = ""):  # type: ignore[no-untyped-def]
    headers = {**OWN, "X-Upload-Filename": name}
    if transcript:
        headers["X-Reference-Transcript"] = quote(transcript)
    return client.put(f"/v1/voices/{voice}/reference", content=_wav(samples), headers=headers)


def test_best_clip_wins_and_pin_overrides(client, ref_dir: Path) -> None:
    noisy = _upload(client, "mubashir-en-us", _noisy(20), "noisy.wav").json()
    clean = _upload(client, "mubashir-en-us", _speechlike(20), "clean.wav").json()
    noisy_id, clean_id = noisy["clip"]["id"], clean["clip"]["id"]
    scores = {c["id"]: c["score"]["quality"] for c in clean["clips"]}
    assert scores[clean_id] > scores[noisy_id]
    assert clean["selection"]["mode"] == "auto"
    # No silent voice change (ND-P1, 2026-12-07): the first clip stays
    # active; the cleaner one is only SUGGESTED until the owner accepts it.
    assert clean["selection"]["active"]["clip"] == noisy_id
    assert clean["selection"]["suggested"]["clip"] == clean_id
    accepted = client.post(
        "/v1/voices/mubashir-en-us/selection", json={"mode": "accept"}, headers=AUTH
    ).json()
    assert accepted["selection"]["active"]["clip"] == clean_id
    assert accepted["selection"]["suggested"] is None
    assert accepted["selection"]["previous_active"][0]["clip"] == noisy_id
    # The active reference is the 15 s window, not the whole 20 s clip.
    samples, sr = read_wav(ref_dir / "mubashir-en-us.wav")
    assert 6.0 <= len(samples) / sr <= 15.05

    pinned = client.post(
        "/v1/voices/mubashir-en-us/selection",
        json={"mode": "pinned", "clip_id": noisy_id},
        headers=AUTH,
    ).json()
    assert pinned["selection"]["active"]["clip"] == noisy_id
    auto = client.post(
        "/v1/voices/mubashir-en-us/selection", json={"mode": "auto"}, headers=AUTH
    ).json()
    assert auto["selection"]["active"]["clip"] == clean_id


def test_deleting_the_active_clip_falls_back_then_empties(client, ref_dir: Path) -> None:
    a = _upload(client, "mubashir-en-gb", _speechlike(12), "a.wav").json()["clip"]["id"]
    b = _upload(client, "mubashir-en-gb", _noisy(12), "b.wav").json()["clip"]["id"]
    after = client.delete(f"/v1/voices/mubashir-en-gb/clips/{a}", headers=AUTH).json()
    assert after["selection"]["active"]["clip"] == b
    empty = client.delete(f"/v1/voices/mubashir-en-gb/clips/{b}", headers=AUTH).json()
    assert empty["clips"] == [] and empty["selection"]["active"] is None
    assert not (ref_dir / "mubashir-en-gb.wav").exists()  # no recording -> voice unavailable
    assert client.delete(f"/v1/voices/mubashir-en-gb/clips/{b}", headers=AUTH).status_code == 404


def test_leading_silence_is_trimmed(client, ref_dir: Path) -> None:
    quiet = (0.0005 * np.random.default_rng(3).standard_normal(3 * SR)).astype(np.float32)
    clip = _upload(client, "mubashir-en-us", np.concatenate([quiet, _speechlike(14)]), "x.wav")
    assert clip.json()["clip"]["best_start_s"] >= 2.8  # starts on speech, not silence


def test_existing_single_reference_is_migrated(client, ref_dir: Path) -> None:
    (ref_dir / "mubashir-en-us.wav").write_bytes(_wav(_speechlike(10)))  # pre-multi-clip layout
    listed = client.get("/v1/voices/mubashir-en-us/clips", headers=AUTH).json()
    assert [c["original_name"] for c in listed["clips"]] == ["existing reference"]
    assert listed["selection"]["active"]["clip"] == listed["clips"][0]["id"]


def test_clip_audio_and_active_audio(client, ref_dir: Path) -> None:
    clip_id = _upload(client, "mubashir-en-us", _speechlike(8), "a.wav").json()["clip"]["id"]
    for which in (clip_id, "active"):
        r = client.get(f"/v1/voices/mubashir-en-us/clips/{which}/audio", headers=AUTH)
        assert r.status_code == 200 and r.content[:4] == b"RIFF"
    assert client.get("/v1/voices/mubashir-en-us/clips/../audio", headers=AUTH).status_code == 404
    assert client.get(f"/v1/voices/mubashir-en-us/clips/{clip_id}/audio").status_code == 401


def test_at_most_ten_clips(client, ref_dir: Path, monkeypatch) -> None:
    import api.reference_library as lib

    monkeypatch.setattr(lib, "MAX_CLIPS", 2)
    for i in range(2):
        assert _upload(client, "mubashir-en-us", _speechlike(6, i), f"{i}.wav").status_code == 200
    r = _upload(client, "mubashir-en-us", _speechlike(6, 5), "3.wav")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "too_many_clips"


def test_urdu_transcript_follows_the_chosen_clip(client, ref_dir: Path, monkeypatch) -> None:
    from tests.test_urdu_engine import FakeUrdu

    monkeypatch.setattr(REGISTRY, "urdu", FakeUrdu())
    _upload(client, "mubashir-ur", _noisy(8), "n.wav", transcript="noisy words")
    assert (ref_dir / "mubashir-ur.txt").read_text(encoding="utf-8").strip() == "noisy words"
    best = _upload(client, "mubashir-ur", _speechlike(8), "c.wav", transcript="clean words")
    assert best.json()["selection"]["suggested"]["clip"] == best.json()["clip"]["id"]
    client.post("/v1/voices/mubashir-ur/selection", json={"mode": "accept"}, headers=AUTH)
    assert (ref_dir / "mubashir-ur.txt").read_text(encoding="utf-8").strip() == "clean words"
    # Urdu uses the whole clip (its transcript must match the audio exactly).
    assert best.json()["clip"]["best_start_s"] == 0.0


def _noisy_start(lead_s: float, speech_s: float) -> np.ndarray:
    # Background noise runs through the whole recording (as in a real room);
    # the speaker only starts after ``lead_s``.
    speech = np.concatenate([np.zeros(int(lead_s * SR), dtype=np.float32), _speechlike(speech_s)])
    noise = (0.02 * np.random.default_rng(4).standard_normal(len(speech))).astype(np.float32)
    return speech + noise


def test_short_clip_skips_leading_noise_when_10s_remain(client, ref_dir: Path) -> None:
    clip = _upload(client, "mubashir-en-us", _noisy_start(3, 11), "n.wav")
    assert clip.json()["clip"]["best_start_s"] >= 2.8


def test_short_clip_is_not_trimmed_below_10s(client, ref_dir: Path) -> None:
    """Measured: trimming a 10.9 s clip to 6.2 s did not improve similarity."""
    clip = _upload(client, "mubashir-en-gb", _noisy_start(4, 7), "n.wav")
    assert clip.json()["clip"]["best_start_s"] == 0.0
