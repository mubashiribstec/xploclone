"""Your voice out of a call recording (Step 3b): extraction + candidates.

A fake speaker embedder tells "voices" apart by pitch (owner 180 Hz, other
person 520 Hz), so the whole pipeline runs without torch. The real encoder
was measured on LibriSpeech calls: docs/DIARISATION.md.
"""

from __future__ import annotations

import io
import shutil
import wave
from pathlib import Path

import numpy as np
import pytest

from api import call_candidates as cc
from api import call_extract as ce
from api.reference_upload import UploadRejected
from api.routes import calls as calls_route

SR = ce.SR
OWNER_HZ, OTHER_HZ = 180.0, 520.0
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def _voice(hz: float, seconds: float, sr: int = SR) -> np.ndarray:
    t = np.arange(int(seconds * sr)) / sr
    # Syllable-like amplitude, so it looks like speech to the energy detector.
    env = 0.6 + 0.4 * np.sin(2 * np.pi * 3.0 * t) ** 2
    return (0.3 * env * np.sin(2 * np.pi * hz * t)).astype(np.float32)


def _embed(chunks):  # type: ignore[no-untyped-def]
    out = []
    for c in chunks:
        spec = np.abs(np.fft.rfft(c))
        f = np.fft.rfftfreq(len(c), 1 / SR)
        a = spec[(f > 150) & (f < 250)].sum()
        b = spec[(f > 450) & (f < 600)].sum()
        v = np.array([a, b, 0.05 * (a + b)], dtype=np.float32)
        out.append(v / (np.linalg.norm(v) + 1e-9))
    return np.stack(out)


def _enrol(x: np.ndarray) -> np.ndarray:
    return _embed([x])[0]


ENROL = _enrol(_voice(OWNER_HZ, 3.0))


def _call() -> tuple[np.ndarray, np.ndarray]:
    parts, labels = [], []
    for i in range(6):
        for hz, mine in ((OWNER_HZ, True), (OTHER_HZ, False)):
            x = _voice(hz, 3.0 + i % 3)
            parts += [x, np.zeros(int(0.4 * SR), np.float32)]
            labels += [np.full(len(x), mine), np.zeros(int(0.4 * SR), bool)]
    return np.concatenate(parts), np.concatenate(labels)


def _covered(res: ce.Result, n: int) -> np.ndarray:
    got = np.zeros(n, bool)
    for s in res.segments:
        got[int(s.start_s * SR) : int(s.end_s * SR)] = True
    return got


def test_only_the_owners_speech_is_kept() -> None:
    x, lab = _call()
    res = ce.extract(x, _embed, ENROL)
    got = _covered(res, len(x))
    assert res.segments, "the owner's turns were found"
    assert (got & ~lab).sum() / got.sum() < 0.01  # precision: the other voice is not kept
    assert (got & lab).sum() / lab.sum() > 0.5  # recall
    assert res.windows_owner > 0 and res.channel == "mono"


def test_a_call_without_the_owner_gives_nothing() -> None:
    x = np.concatenate([_voice(OTHER_HZ, 4.0), np.zeros(SR // 2, np.float32)] * 4)
    assert ce.extract(x, _embed, ENROL).segments == []


def test_silence_is_not_speech() -> None:
    res = ce.extract(np.zeros(SR * 10, np.float32), _embed, ENROL)
    assert res.segments == [] and res.total_speech_s == 0.0


def test_stereo_call_uses_the_owners_side() -> None:
    x, lab = _call()
    left = np.where(lab, x, 0.0).astype(np.float32)
    right = np.where(~lab, x, 0.0).astype(np.float32)
    res = ce.extract(np.stack([right, left], 1), _embed, ENROL)
    assert res.channel == "right"
    assert res.segments


def test_segments_respect_min_and_max_length() -> None:
    x = _voice(OWNER_HZ, 50.0)
    res = ce.extract(x, _embed, ENROL, ce.Settings(max_segment_s=20.0))
    assert res.segments
    assert all(1.5 <= s.duration_s <= 20.0 for s in res.segments)


def test_grouping_into_candidates() -> None:
    segs = [ce.Segment(i * 4.0, i * 4.0 + 3.0, 0.9) for i in range(10)]
    groups = cc._group(segs)
    assert groups
    for g in groups:
        total = sum(s.duration_s for s in g) + cc.GAP_S * (len(g) - 1)
        assert cc.MIN_CANDIDATE_S <= total <= cc.MAX_CANDIDATE_S
    assert cc._group([ce.Segment(0, 2.0, 0.9)]) == []  # too little: no candidate


def _wav_bytes(x: np.ndarray, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def _with_reference(ref: Path, voice: str = "mubashir-en-us") -> None:
    (ref / f"{voice}.wav").write_bytes(_wav_bytes(_voice(OWNER_HZ, 6.0)))


@needs_ffmpeg
def test_process_call_keeps_only_candidates_and_never_the_call(tmp_path: Path) -> None:
    _with_reference(tmp_path)
    x, _lab = _call()
    out = cc.process_call(tmp_path, "mubashir-en-us", _wav_bytes(x), (_embed, _enrol), "call.wav")
    assert out["candidates"], out
    files = sorted(p.name for p in tmp_path.rglob("*") if p.is_file())
    # Only the existing reference plus the candidates: no copy of the call.
    assert all(n == "mubashir-en-us.wav" or n.endswith((".wav", ".json")) for n in files)
    cand_dir = tmp_path / "mubashir-en-us" / "call-candidates"
    wavs = list(cand_dir.glob("*.wav"))
    assert len(wavs) == len(out["candidates"])
    total = sum(m["duration_s"] for m in out["candidates"])
    assert total < out["call_s"] / 2 + 1  # the other half (the other person) is gone
    for c in out["candidates"]:
        assert cc.MIN_CANDIDATE_S <= c["duration_s"] <= cc.MAX_CANDIDATE_S + 0.5


@needs_ffmpeg
def test_candidate_accept_adds_a_recording_and_delete_works(tmp_path: Path) -> None:
    from api.reference_library import ClipStore

    _with_reference(tmp_path)
    x, _ = _call()
    out = cc.process_call(tmp_path, "mubashir-en-us", _wav_bytes(x), (_embed, _enrol))
    first, *rest = [c["id"] for c in out["candidates"]]
    before = len(ClipStore(tmp_path).list("mubashir-en-us")["clips"])
    stored = cc.accept(tmp_path, "mubashir-en-us", first)
    assert len(stored["clips"]) == before + 1
    assert cc.audio_path(tmp_path, "mubashir-en-us", first) is None  # moved, not copied twice
    if rest:
        assert cc.delete(tmp_path, "mubashir-en-us", rest[0])
        assert cc.audio_path(tmp_path, "mubashir-en-us", rest[0]) is None


def test_needs_an_existing_recording(tmp_path: Path) -> None:
    with pytest.raises(UploadRejected) as exc:
        cc.process_call(tmp_path, "mubashir-en-us", b"x", (_embed, _enrol))
    assert exc.value.code == "needs_reference"


def test_refused_recordings_are_refused(tmp_path: Path) -> None:
    _with_reference(tmp_path)
    with pytest.raises(UploadRejected) as exc:
        cc.process_call(
            tmp_path, "mubashir-en-us", b"x", (_embed, _enrol), "AUD-20261023-WA0001.opus"
        )
    assert exc.value.code == "refused_recording"


# ── The HTTP endpoints ──────────────────────────────────────────────────────

CALL_HEADERS = {"X-Own-Voice-Confirmed": "true", "X-Other-Party-Consent": "true"}


@pytest.fixture()
def api(client, tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    from api.engine import REGISTRY

    ref = tmp_path / "reference"
    ref.mkdir()
    monkeypatch.setattr(REGISTRY, "ref_dir", ref)
    monkeypatch.setattr(calls_route, "_call_embedders", lambda: (_embed, _enrol))
    return client, ref


def _post_call(client, body: bytes, **headers: str):  # type: ignore[no-untyped-def]
    from tests.conftest import AUTH

    return client.post("/v1/voices/mubashir-en-us/call", content=body, headers={**AUTH, **headers})


@pytest.mark.parametrize(
    ("headers", "code"),
    [
        ({}, "consent_required"),
        ({"X-Own-Voice-Confirmed": "true"}, "other_party_consent_required"),
        ({**CALL_HEADERS, "X-Upload-Filename": "AUD-20261023-WA0001.opus"}, "refused_recording"),
    ],
)
def test_call_needs_both_confirmations(api, headers: dict[str, str], code: str) -> None:
    client, ref = api
    _with_reference(ref)
    r = _post_call(client, b"RIFF", **headers)
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == code


def test_call_without_a_recording_is_refused(api) -> None:
    client, _ref = api
    r = _post_call(client, _wav_bytes(_call()[0]), **CALL_HEADERS)
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "needs_reference"


def test_only_the_owner_may_upload_a_call(api) -> None:
    from tests.conftest import AUTH

    client, ref = api
    _with_reference(ref)
    admin = {**AUTH, "X-XploClone-Role": "admin", "X-XploClone-User": "admin"}
    made = client.post(
        "/v1/users", json={"username": "friend", "password": "a-long-pass-phrase-1"}, headers=admin
    )
    assert made.status_code == 201, made.text
    r = client.post(
        "/v1/voices/mubashir-en-us/call",
        content=b"x",
        headers={
            **AUTH,
            **CALL_HEADERS,
            "X-XploClone-User": "friend",
            "X-XploClone-Role": "member",
        },
    )
    assert r.status_code == 403  # a member cannot use the admin's voice
    assert r.json()["detail"]["code"] == "not_your_voice"


@needs_ffmpeg
def test_call_flow_end_to_end(api) -> None:
    from tests.conftest import AUTH

    client, ref = api
    _with_reference(ref)
    r = _post_call(client, _wav_bytes(_call()[0]), **CALL_HEADERS, **{"X-Upload-Filename": "c.wav"})
    assert r.status_code == 200, r.text
    found = r.json()["candidates"]
    assert found
    listed = client.get("/v1/voices/mubashir-en-us/call-candidates", headers=AUTH).json()
    assert [c["id"] for c in listed["candidates"]] == sorted(
        (c["id"] for c in found), key=lambda i: next(c["from_s"] for c in found if c["id"] == i)
    )
    cid = found[0]["id"]
    audio = client.get(f"/v1/voices/mubashir-en-us/call-candidates/{cid}/audio", headers=AUTH)
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"
    ok = client.post(f"/v1/voices/mubashir-en-us/call-candidates/{cid}/accept", headers=AUTH)
    assert ok.status_code == 200, ok.text
    assert ok.json()["clip"]["id"]
    gone = client.get(f"/v1/voices/mubashir-en-us/call-candidates/{cid}/audio", headers=AUTH)
    assert gone.status_code == 404
    # Nothing of the call itself is on disk: only reference, clips and candidates.
    for p in ref.rglob("*"):
        assert "call" not in p.name or p.is_dir()


@needs_ffmpeg
def test_too_long_call_is_refused_without_decoding_it_all(tmp_path: Path, monkeypatch) -> None:
    _with_reference(tmp_path)
    monkeypatch.setattr(cc, "MAX_CALL_SECONDS", 20.0)
    x, _ = _call()  # ~60 s
    with pytest.raises(UploadRejected) as exc:
        cc.process_call(tmp_path, "mubashir-en-us", _wav_bytes(x), (_embed, _enrol))
    assert exc.value.code == "too_long"


@needs_ffmpeg
def test_candidate_metadata_has_no_file_name(tmp_path: Path) -> None:
    _with_reference(tmp_path)
    x, _ = _call()
    out = cc.process_call(
        tmp_path, "mubashir-en-us", _wav_bytes(x), (_embed, _enrol), "call with Sara.m4a"
    )
    assert out["candidates"]
    stored = (tmp_path / "mubashir-en-us" / "call-candidates").glob("*.json")
    assert all("Sara" not in p.read_text() for p in stored)
