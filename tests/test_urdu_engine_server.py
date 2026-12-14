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


# ── Cancel, progress, restart (2026-12-07) ─────────────────────────────────


class Qwen3DecoderLayer:
    def __init__(self) -> None:
        self.hooks: list[object] = []

    def register_forward_pre_hook(self, fn):  # type: ignore[no-untyped-def]
        self.hooks.append(fn)

    def named_modules(self):  # type: ignore[no-untyped-def]
        yield "", self

    def __call__(self) -> None:
        for h in self.hooks:
            h(self, ())  # type: ignore[operator]


class LayeredModel(FakeModel):
    """generate() runs num_step x layers, through the cancel hooks."""

    def __init__(self, layers: int = 4, delay: float = 0.01) -> None:
        super().__init__()
        self.layers = [Qwen3DecoderLayer() for _ in range(layers)]
        self.delay = delay
        self.calls = 0

    def named_modules(self):  # type: ignore[no-untyped-def]
        yield "", self
        for i, layer in enumerate(self.layers):
            yield f"layers.{i}", layer

    def generate(self, text, language, voice_clone_prompt, num_step):  # type: ignore[no-untyped-def]
        import time as _t

        for _ in range(num_step):
            for layer in self.layers:
                layer()
                self.calls += 1
                _t.sleep(self.delay)
        return [np.zeros(2400, dtype=np.float32)]


@pytest.fixture()
def layered(srv, monkeypatch):  # type: ignore[no-untyped-def]
    client, tmp = srv
    model = LayeredModel()
    monkeypatch.setattr(server.S, "model", model)
    monkeypatch.setattr(server.S, "jobs", {})
    server._install_hooks(model)
    return client, model


def test_job_progress_and_done(layered) -> None:
    client, model = layered
    r = client.post("/synthesize", json=_req(job_id="ab12cd34ef", num_step=4))
    assert r.status_code == 200
    status = client.get("/jobs/ab12cd34ef").json()
    assert status["state"] == "done" and status["fraction"] == 1.0
    assert status["layer_calls"] == status["layer_calls_expected"] == 16
    assert server.S.progress_layers == 4


def test_cancel_stops_generation_inside_the_model(layered) -> None:
    import threading

    client, model = layered
    model.delay = 0.02
    result: dict[str, object] = {}

    def run() -> None:
        result["r"] = client.post("/synthesize", json=_req(job_id="feedbeef01", num_step=40))

    t = threading.Thread(target=run)
    t.start()
    import time as _t

    for _ in range(100):
        _t.sleep(0.02)
        st = client.get("/jobs/feedbeef01")
        if st.status_code == 200 and st.json()["layer_calls"] > 5:
            break
    progress = st.json()["fraction"]
    assert 0 < progress < 1
    assert client.post("/jobs/feedbeef01/cancel").status_code == 200
    t.join(timeout=5)
    r = result["r"]
    assert r.status_code == 409 and r.json()["detail"]["code"] == "cancelled"  # type: ignore[attr-defined]
    assert model.calls < 40 * 4  # stopped long before the end
    assert client.get("/jobs/feedbeef01").json()["state"] == "cancelled"


def test_cancel_that_arrives_before_the_job_stops_it_at_once(layered) -> None:
    client, model = layered
    assert client.post("/jobs/0123456789/cancel").status_code == 200
    r = client.post("/synthesize", json=_req(job_id="0123456789"))
    assert r.status_code == 409
    assert model.calls == 0


def test_job_endpoints_need_the_token(layered, monkeypatch) -> None:
    client, _ = layered
    monkeypatch.setattr(server, "TOKEN", "s3cret")
    assert client.post("/jobs/0123456789/cancel").status_code == 401
    assert client.get("/jobs/0123456789").status_code == 401
    assert client.post("/admin/restart").status_code == 401
    ok = client.post("/jobs/0123456789/cancel", headers={"Authorization": "Bearer s3cret"})
    assert ok.status_code == 200


def test_restart_exits_the_process_for_docker_to_restart(layered, monkeypatch) -> None:
    client, _ = layered
    exits: list[int] = []

    class InstantTimer:
        def __init__(self, delay, fn):  # type: ignore[no-untyped-def]
            self.fn = fn

        def start(self) -> None:
            self.fn()

    monkeypatch.setattr(server.threading, "Timer", InstantTimer)
    monkeypatch.setattr(server.os, "_exit", lambda code: exits.append(code))
    assert client.post("/admin/restart").json() == {"restarting": True}
    assert exits == [75]


def test_health_shows_one_worker_and_start_time(srv) -> None:
    client, _ = srv
    h = client.get("/health").json()
    assert h["workers"] == 1 and h["started_at"]
