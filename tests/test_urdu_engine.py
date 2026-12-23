"""Urdu through the API with a fake Urdu engine (no OmniVoice in tests).

The conftest client fakes REGISTRY.synthesize/ensure_loaded and makes Urdu
fail; these tests put the REAL registry methods back so the Urdu routing in
api/engine.py is what runs.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import types
import wave
from pathlib import Path

import pytest

from api.audio import sine_pcm16
from api.engine import REGISTRY, EngineRegistry
from tests.conftest import AUTH


class FakeUrdu:
    def __init__(self, state: str = "loaded", sample_rate: int = 24000) -> None:
        self.url = "http://urdu.test"
        self._state = state
        self.sample_rate = sample_rate
        self.calls: list[tuple[str, str]] = []

    @property
    def configured(self) -> bool:
        return True

    def state(self, max_age_s: float = 3.0) -> str:
        return self._state

    def synthesize(
        self, text: str, ref_text: str, ref_file: str = "", job_id: str | None = None
    ) -> tuple[bytes, int]:
        self.calls.append((text, ref_text))
        return sine_pcm16(0.2), self.sample_rate


@pytest.fixture()
def urdu(client, tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    ref = tmp_path / "reference"
    ref.mkdir()
    fake = FakeUrdu()
    monkeypatch.setattr(REGISTRY, "ref_dir", ref)
    monkeypatch.setattr(REGISTRY, "urdu", fake)
    for name in ("synthesize", "synthesize_one", "ensure_loaded", "has_reference"):
        monkeypatch.setattr(
            REGISTRY, name, types.MethodType(getattr(EngineRegistry, name), REGISTRY)
        )
    from api.state import AUDIO_CACHE

    AUDIO_CACHE.clear()
    return types.SimpleNamespace(fake=fake, ref=ref, client=client)


def _install_clip(ref: Path, transcript: str = "This is my voice.") -> None:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(24000)
        w.writeframes(sine_pcm16(1.0))
    (ref / "mubashir-ur.wav").write_bytes(buf.getvalue())
    if transcript:
        (ref / "mubashir-ur.txt").write_text(transcript, encoding="utf-8")


def _tts(client, text: str = "میرا نمبر 123 ہے۔"):  # type: ignore[no-untyped-def]
    return client.post("/v1/tts", json={"voice_id": "mubashir-ur", "text": text}, headers=AUTH)


def test_urdu_synthesises_through_the_urdu_engine(urdu) -> None:
    _install_clip(urdu.ref)
    r = _tts(urdu.client)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "audio/wav"
    text, ref_text = urdu.fake.calls[0]
    assert "ایک سو تئیس" in text and not any(ch.isdigit() for ch in text)  # Urdu words
    assert "hundred" not in text  # never the English normaliser
    assert ref_text == "This is my voice."


def test_voices_and_health_report_urdu_ready(urdu) -> None:
    _install_clip(urdu.ref)
    voices = {v["voice_id"]: v for v in urdu.client.get("/v1/voices").json()["voices"]}
    assert voices["mubashir-ur"]["status"] == "loaded"
    assert voices["mubashir-ur"]["engine"] == "omnivoice"
    assert urdu.client.get("/health").json()["engines"]["ur"] == "loaded"


@pytest.mark.parametrize(
    ("setup", "expect"),
    [
        ("no_clip", "Upload one"),
        ("no_transcript", "Upload one"),
        ("loading", "loading"),
        ("unreachable", "unreachable"),
    ],
)
def test_urdu_not_ready_is_a_clear_503_never_a_fallback(urdu, setup: str, expect: str) -> None:
    if setup != "no_clip":
        _install_clip(urdu.ref, transcript="" if setup == "no_transcript" else "Hi.")
    if setup in ("loading", "unreachable"):
        urdu.fake._state = setup
    r = _tts(urdu.client)
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "engine_unavailable"
    assert expect in r.json()["detail"]["message"]
    assert urdu.fake.calls == []


def test_wrong_sample_rate_is_refused_not_mislabelled(urdu) -> None:
    _install_clip(urdu.ref)
    urdu.fake.sample_rate = 16000
    r = _tts(urdu.client)
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "synthesis_failed"


needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
OWN = {**AUTH, "X-Own-Voice-Confirmed": "true"}


def _tone(tmp_path: Path, seconds: float) -> bytes:
    out = tmp_path / f"t{seconds}.opus"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", f"sine=frequency=220:duration={seconds}", "-c:a", "libopus", str(out)],
        check=True,
    )  # fmt: skip
    return out.read_bytes()


@needs_ffmpeg
def test_urdu_upload_needs_a_transcript(urdu, tmp_path) -> None:
    r = urdu.client.put("/v1/voices/mubashir-ur/reference", content=_tone(tmp_path, 8), headers=OWN)
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "transcript_required"
    assert not (urdu.ref / "mubashir-ur.wav").exists()


@needs_ffmpeg
def test_urdu_upload_stores_clip_and_transcript(urdu, tmp_path) -> None:
    from urllib.parse import quote

    headers = {**OWN, "X-Reference-Transcript": quote("السلام علیکم، یہ میری آواز ہے۔")}
    r = urdu.client.put(
        "/v1/voices/mubashir-ur/reference", content=_tone(tmp_path, 8), headers=headers
    )
    assert r.status_code == 200, r.text
    stored = (urdu.ref / "mubashir-ur.txt").read_text(encoding="utf-8").strip()
    assert stored == "السلام علیکم، یہ میری آواز ہے۔"
    assert r.json()["status"] == "loaded"


@needs_ffmpeg
def test_urdu_upload_longer_than_20s_is_refused(urdu, tmp_path) -> None:
    headers = {**OWN, "X-Reference-Transcript": "hello"}
    r = urdu.client.put(
        "/v1/voices/mubashir-ur/reference", content=_tone(tmp_path, 25), headers=headers
    )
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "too_long"
    assert not (urdu.ref / "mubashir-ur.txt").exists()
