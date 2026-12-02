"""urdu_engine/server.py with a fake OmniVoice model (no torch needed)."""

from __future__ import annotations

import os

import numpy as np
import pytest
from fastapi.testclient import TestClient

import urdu_engine.server as server


class FakeModel:
    sampling_rate = 24000

    def __init__(self) -> None:
        self.prompts = 0
        self.texts: list[str] = []

    def create_voice_clone_prompt(self, ref_audio: str, ref_text: str) -> object:
        self.prompts += 1
        return (ref_audio, ref_text)

    def generate(self, text: str, language: str, voice_clone_prompt: object, num_step: int):  # type: ignore[no-untyped-def]
        assert language == "ur"
        self.texts.append(text)
        return [np.array([0.0, 0.5, -0.5, 2.0, np.nan], dtype=np.float32)]


@pytest.fixture()
def srv(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(server, "REF_DIR", tmp_path)
    monkeypatch.setattr(server.S, "state", "loaded")
    monkeypatch.setattr(server.S, "model", FakeModel())
    monkeypatch.setattr(server.S, "prompts", {})
    monkeypatch.setattr(server, "load_with_retries", lambda: None)  # no real load
    (tmp_path / "mubashir-ur.wav").write_bytes(b"RIFF....")
    with TestClient(server.app) as client:
        yield client, tmp_path


def _req(**kw: object) -> dict[str, object]:
    return {"text": "السلام علیکم", "ref_file": "mubashir-ur.wav", "ref_text": "Hi.", **kw}


def test_synthesize_returns_clipped_pcm16(srv) -> None:
    client, _ = srv
    r = client.post("/synthesize", json=_req())
    assert r.status_code == 200
    assert r.headers["X-Sample-Rate"] == "24000"
    samples = np.frombuffer(r.content, dtype="<i2").tolist()
    assert samples == [0, 16383, -16383, 32767, 0]  # clipped, NaN -> 0


@pytest.mark.parametrize("ref", ["../etc/passwd.wav", "sub/x.wav", "mubashir-ur.txt"])
def test_ref_file_must_be_a_plain_wav_name(srv, ref: str) -> None:
    client, _ = srv
    assert client.post("/synthesize", json=_req(ref_file=ref)).status_code == 400


def test_missing_reference_is_404(srv) -> None:
    client, _ = srv
    assert client.post("/synthesize", json=_req(ref_file="nope.wav")).status_code == 404


def test_not_loaded_is_503(srv, monkeypatch) -> None:
    client, _ = srv
    monkeypatch.setattr(server.S, "state", "loading")
    r = client.post("/synthesize", json=_req())
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "engine_loading"


def test_voice_prompt_is_cached_and_refreshed_when_the_clip_changes(srv) -> None:
    client, ref_dir = srv
    model = server.S.model
    client.post("/synthesize", json=_req())
    client.post("/synthesize", json=_req())
    assert model.prompts == 1  # reused
    clip = ref_dir / "mubashir-ur.wav"
    clip.write_bytes(b"RIFF....new")
    st = clip.stat()
    os.utime(clip, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    client.post("/synthesize", json=_req())
    assert model.prompts == 2  # new clip -> new prompt
    client.post("/synthesize", json=_req(ref_text="Something else."))
    assert model.prompts == 3  # new transcript -> new prompt
    assert len(server.S.prompts) == 1  # old prompts for the file dropped


def test_health_reports_state(srv) -> None:
    client, _ = srv
    body = client.get("/health").json()
    assert body["engine_state"] == "loaded"
    assert body["revision_pinned"] == server.REVISION


def test_engine_token_is_enforced_when_set(srv, monkeypatch) -> None:
    """Audit P2: other containers on the Compose network cannot synthesise."""
    client, _ = srv
    monkeypatch.setattr(server, "TOKEN", "s3cret")
    assert client.post("/synthesize", json=_req()).status_code == 401
    bad = {"Authorization": "Bearer nope"}
    assert client.post("/synthesize", json=_req(), headers=bad).status_code == 401
    good = {"Authorization": "Bearer s3cret"}
    assert client.post("/synthesize", json=_req(), headers=good).status_code == 200


def test_api_client_sends_the_token(monkeypatch) -> None:
    import httpx

    from api.urdu_client import UrduEngine

    seen: dict[str, str] = {}

    def fake_post(url, json, headers, timeout, trust_env):  # type: ignore[no-untyped-def]
        seen.update(headers)
        return httpx.Response(200, content=b"\x00\x00", headers={"X-Sample-Rate": "24000"})

    monkeypatch.setattr(httpx, "post", fake_post)
    UrduEngine("http://urdu:8001", 5, token="s3cret").synthesize("سلام", "Hi.")
    assert seen == {"Authorization": "Bearer s3cret"}
