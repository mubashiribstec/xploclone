"""PUT /v1/voices/{voice_id}/reference — owner uploads a reference clip.

Uses the real ffmpeg/ffprobe (skipped if they are not installed) on
generated tones — no real person's voice anywhere in the tests.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import soundfile as sf

from api.engine import REGISTRY
from api.routes import voices as voices_route
from tests.conftest import AUTH

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg"
)

OWN = {**AUTH, "X-Own-Voice-Confirmed": "true", "Content-Type": "audio/ogg"}


def _files(ref_dir: Path) -> list[str]:
    """Every file under the reference folder (relative), temp files included."""
    return sorted(str(p.relative_to(ref_dir)) for p in ref_dir.rglob("*") if p.is_file())


def _tone(tmp_path: Path, seconds: float, name: str = "note.opus") -> bytes:
    out = tmp_path / name
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
            "-i", f"sine=frequency=220:duration={seconds}", "-c:a", "libopus", str(out),
        ],
        check=True,
    )  # fmt: skip
    return out.read_bytes()


@pytest.fixture()
def ref_dir(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    d = tmp_path / "reference"
    d.mkdir()
    monkeypatch.setattr(REGISTRY, "ref_dir", d)
    return d


def test_upload_converts_and_installs(client, ref_dir, tmp_path) -> None:
    from api.state import AUDIO_CACHE

    AUDIO_CACHE.put("stale-entry", b"\x00\x00")
    r = client.put("/v1/voices/mubashir-en-us/reference", content=_tone(tmp_path, 8), headers=OWN)
    assert r.status_code == 200, r.text
    assert r.json()["voice_id"] == "mubashir-en-us"
    assert r.json()["duration_s"] == pytest.approx(8.0, abs=0.2)
    info = sf.info(str(ref_dir / "mubashir-en-us.wav"))
    assert (info.samplerate, info.channels, info.subtype) == (48000, 1, "PCM_16")
    assert AUDIO_CACHE.get("stale-entry") is None  # old-clip audio is never served
    clip_id = r.json()["clip"]["id"]
    assert _files(ref_dir) == sorted(
        [
            f"mubashir-en-us/clips/{clip_id}.json",
            f"mubashir-en-us/clips/{clip_id}.wav",
            "mubashir-en-us/selection.json",
            "mubashir-en-us.wav",
        ]
    )  # no temp files left behind


def test_upload_requires_own_voice_confirmation(client, ref_dir, tmp_path) -> None:
    headers = {k: v for k, v in OWN.items() if k != "X-Own-Voice-Confirmed"}
    r = client.put(
        "/v1/voices/mubashir-en-us/reference", content=_tone(tmp_path, 8), headers=headers
    )
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "consent_required"
    assert list(ref_dir.iterdir()) == []


def test_upload_refuses_other_peoples_recordings(client, ref_dir, tmp_path) -> None:
    headers = {**OWN, "X-Upload-Filename": "AUD-20261023-WA0001.opus"}
    r = client.put(
        "/v1/voices/mubashir-en-gb/reference", content=_tone(tmp_path, 8), headers=headers
    )
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "refused_recording"
    assert list(ref_dir.iterdir()) == []


def test_upload_urdu_is_refused_no_fallback(client, ref_dir, tmp_path) -> None:
    r = client.put("/v1/voices/mubashir-ur/reference", content=_tone(tmp_path, 8), headers=OWN)
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "engine_unavailable"


def test_upload_unknown_voice(client, ref_dir, tmp_path) -> None:
    r = client.put("/v1/voices/someone-else/reference", content=b"x", headers=OWN)
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "unknown_voice"


def test_upload_requires_api_key(client, ref_dir, tmp_path) -> None:
    headers = {k: v for k, v in OWN.items() if k != "Authorization"}
    r = client.put(
        "/v1/voices/mubashir-en-us/reference", content=_tone(tmp_path, 8), headers=headers
    )
    assert r.status_code == 401
    assert list(ref_dir.iterdir()) == []


def test_upload_not_audio_leaves_nothing_behind(client, ref_dir) -> None:
    r = client.put("/v1/voices/mubashir-en-us/reference", content=b"not audio" * 100, headers=OWN)
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "not_audio"
    assert _files(ref_dir) == []  # no partial file left


def test_too_short_upload_keeps_the_existing_clip(client, ref_dir, tmp_path) -> None:
    ok = client.put("/v1/voices/mubashir-en-us/reference", content=_tone(tmp_path, 8), headers=OWN)
    assert ok.status_code == 200
    before = (ref_dir / "mubashir-en-us.wav").read_bytes()
    short = _tone(tmp_path, 2, "short.opus")
    r = client.put("/v1/voices/mubashir-en-us/reference", content=short, headers=OWN)
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "too_short"
    assert (ref_dir / "mubashir-en-us.wav").read_bytes() == before  # atomic: untouched
    assert len([f for f in _files(ref_dir) if f.endswith(".json") and "clips/" in f]) == 1


def test_upload_too_large(client, ref_dir, monkeypatch) -> None:
    monkeypatch.setattr(voices_route, "MAX_UPLOAD_BYTES", 1000)
    r = client.put("/v1/voices/mubashir-en-us/reference", content=b"\x00" * 5000, headers=OWN)
    assert r.status_code == 413
    assert r.json()["detail"]["code"] == "too_large"
