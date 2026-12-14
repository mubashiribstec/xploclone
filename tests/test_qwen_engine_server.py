"""qwen_engine/server.py with a fake Qwen3-TTS model (no torch, no weights).

Covers: lazy load on the first job, the free-memory guard, cancel inside the
model, estimated progress, unload (on request and when idle), token checks.
The real model was run in the sandbox: docs/BUILD-LOG.md 2026-12-14.
"""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

import qwen_engine.server as server

TOKEN = "qwen-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class Qwen3TTSTalkerDecoderLayer:
    """Named like the real talker layer, so the progress counter sees it."""

    def __init__(self) -> None:
        self.hooks: list[object] = []

    def register_forward_pre_hook(self, hook):  # type: ignore[no-untyped-def]
        self.hooks.append(hook)

    def __call__(self) -> None:
        for hook in self.hooks:
            hook(self, ())


class FakeInner:
    def __init__(self, layers: int) -> None:
        self.layers = [Qwen3TTSTalkerDecoderLayer() for _ in range(layers)]

    def named_modules(self):  # type: ignore[no-untyped-def]
        return [(f"talker.layers.{i}", m) for i, m in enumerate(self.layers)]


class FakeQwenModel:
    def __init__(self, layers: int = 4, frames: int = 10, delay: float = 0.0) -> None:
        self.model = FakeInner(layers)
        self.frames = frames
        self.delay = delay
        self.prompts = 0
        self.started = threading.Event()

    def create_voice_clone_prompt(self, ref_audio: str, x_vector_only_mode: bool):  # type: ignore[no-untyped-def]
        assert x_vector_only_mode is True  # no transcript for English voices
        self.prompts += 1
        return {"ref": ref_audio}

    def generate_voice_clone(self, text, language, voice_clone_prompt, max_new_tokens):  # type: ignore[no-untyped-def]
        assert language == "English"
        assert max_new_tokens <= 2048
        self.started.set()
        for _ in range(self.frames):
            for layer in self.model.layers:
                layer()
            time.sleep(self.delay)
        return [np.array([0.0, 0.5, -0.5, 2.0], dtype=np.float32)], 24000


@pytest.fixture()
def srv(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    loads: list[FakeQwenModel] = []

    def fake_load() -> FakeQwenModel:
        model = FakeQwenModel(**srv_opts)
        loads.append(model)
        server.S.revision = server.REVISION
        return model

    srv_opts: dict[str, object] = {}
    monkeypatch.setattr(server, "REF_DIR", tmp_path)
    monkeypatch.setattr(server, "TOKEN", TOKEN)
    monkeypatch.setattr(server, "_load_model", fake_load)
    monkeypatch.setattr(server, "free_gb", lambda: 20.0)
    monkeypatch.setattr(server, "S", server._State())
    (tmp_path / "mubashir-en-us.wav").write_bytes(b"RIFF....")
    with TestClient(server.app) as client:
        yield client, loads, srv_opts


def _req(**kw: object) -> dict[str, object]:
    return {"text": "Hello there, this is a test.", "ref_file": "mubashir-en-us.wav", **kw}


def test_lazy_load_on_first_job_then_reuse(srv) -> None:
    client, loads, _ = srv
    assert client.get("/health").json()["engine_state"] == "not_loaded"
    assert loads == []  # nothing loaded at startup
    r = client.post("/synthesize", json=_req(), headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.headers["X-Sample-Rate"] == "24000"
    assert np.frombuffer(r.content, dtype="<i2").tolist() == [0, 16383, -16383, 32767]
    client.post("/synthesize", json=_req(), headers=AUTH)
    assert len(loads) == 1
    assert loads[0].prompts == 1  # speaker prompt cached
    assert client.get("/health").json()["engine_state"] == "loaded"


def test_refuses_to_load_without_enough_free_memory(srv, monkeypatch) -> None:
    client, loads, _ = srv
    monkeypatch.setattr(server, "free_gb", lambda: 2.5)
    r = client.post("/synthesize", json=_req(), headers=AUTH)
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "not_enough_memory"
    assert "2.5 GB free" in r.json()["detail"]["message"]
    assert loads == []


def test_token_required(srv) -> None:
    client, _, _ = srv
    assert client.post("/synthesize", json=_req()).status_code == 401
    assert client.post("/admin/unload").status_code == 401


@pytest.mark.parametrize("ref", ["../x.wav", "a/b.wav", "x.txt"])
def test_ref_must_be_plain_wav_name(srv, ref: str) -> None:
    client, _, _ = srv
    assert client.post("/synthesize", json=_req(ref_file=ref), headers=AUTH).status_code == 400


def test_cancel_inside_the_model(srv) -> None:
    client, loads, opts = srv
    opts.update(frames=400, delay=0.01)
    result: dict[str, object] = {}

    def run() -> None:
        r = client.post("/synthesize", json=_req(job_id="abcdef0123456789"), headers=AUTH)
        result["status"], result["body"] = r.status_code, r.json()

    t = threading.Thread(target=run)
    t.start()
    for _ in range(300):
        if loads and loads[0].started.is_set():
            break
        time.sleep(0.01)
    time.sleep(0.1)
    progress = client.get("/jobs/abcdef0123456789", headers=AUTH).json()
    assert progress["state"] == "generating" and progress["estimated"] is True
    assert 0 < progress["fraction"] <= 0.95
    started = time.monotonic()
    client.post("/jobs/abcdef0123456789/cancel", headers=AUTH)
    t.join(5)
    assert time.monotonic() - started < 1.0
    assert result["status"] == 409
    assert result["body"]["detail"]["code"] == "cancelled"
    # The engine is free again: the next job runs.
    opts.update(frames=3, delay=0.0)
    assert client.post("/synthesize", json=_req(), headers=AUTH).status_code == 200


def test_cancel_before_start(srv) -> None:
    client, loads, _ = srv
    client.post("/jobs/0123456789abcdef/cancel", headers=AUTH)
    r = client.post("/synthesize", json=_req(job_id="0123456789abcdef"), headers=AUTH)
    assert r.status_code == 409
    assert loads == []  # never loaded for a cancelled job


def test_unload_on_request_and_when_idle(srv, monkeypatch) -> None:
    client, loads, _ = srv
    client.post("/synthesize", json=_req(), headers=AUTH)
    assert client.post("/admin/unload", headers=AUTH).json()["unloaded"] is True
    assert server.S.model is None
    assert client.get("/health").json()["engine_state"] == "not_loaded"
    client.post("/synthesize", json=_req(), headers=AUTH)  # loads again
    assert len(loads) == 2
    server.S.last_used = time.monotonic() - 10_000
    monkeypatch.setattr(server, "IDLE_UNLOAD_S", 60.0)
    assert server.unload("idle test") is True


def test_health_never_loads(srv) -> None:
    client, loads, _ = srv
    h = client.get("/health").json()
    assert h["lazy"] is True and h["workers"] == 1
    assert h["revision_pinned"] == "fd4b254389122332181a7c3db7f27e918eec64e3"
    assert loads == []


def test_free_gb_uses_the_container_limit(monkeypatch, tmp_path) -> None:
    def fake_read_int(path: str) -> int | None:
        limits = {"/sys/fs/cgroup/memory.max": 10, "/sys/fs/cgroup/memory.current": 7}
        return limits[path] * 1024**3 if path in limits else None

    monkeypatch.setattr(server, "_read_int", fake_read_int)
    # The host's own memory.stat must not leak in (it did on the CI runner).
    monkeypatch.setattr(server, "_stat", lambda path, key: 0)
    assert server.free_gb() <= 3.0


def test_page_cache_is_not_counted_as_used(monkeypatch) -> None:
    """The 4.3 GB of weights just read sit in the page cache, charged to the
    container; the kernel drops them on demand, so they are room, not use."""
    limits = {"/sys/fs/cgroup/memory.max": 10, "/sys/fs/cgroup/memory.current": 7}
    monkeypatch.setattr(server, "_read_int", lambda p: limits[p] * 1024**3 if p in limits else None)
    monkeypatch.setattr(server, "_stat", lambda p, k: 4 * 1024**3 if k == "inactive_file" else 0)
    assert server._cgroup_room_gb() == 7.0  # 10 - (7 - 4)


def test_reload_after_unload_is_not_refused(srv, monkeypatch) -> None:
    """Measured 2026-12-14: after an unload the process still held 3.0 GB
    (freed, not returned), the host showed 7.2 GB free and the guard (8 GB)
    refused to load again. Memory the process holds counts as reusable."""
    client, loads, _ = srv
    monkeypatch.setattr(server.S, "base_rss_gb", 0.1)
    monkeypatch.setattr(server, "_rss_gb", lambda: 3.1)  # 3.0 GB held after unload
    monkeypatch.setattr(server, "free_gb", lambda: 7.2)
    assert client.post("/synthesize", json=_req(), headers=AUTH).status_code == 200
    assert len(loads) == 1


def test_load_endpoint(srv, monkeypatch) -> None:
    client, loads, _ = srv
    assert client.post("/load").status_code == 401
    r = client.post("/load", headers=AUTH)
    assert r.status_code == 200 and r.json()["engine_state"] == "loaded"
    assert len(loads) == 1
    monkeypatch.setattr(server, "free_gb", lambda: 1.0)
    client.post("/admin/unload", headers=AUTH)
    r = client.post("/load", headers=AUTH)
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "not_enough_memory"


def test_cancel_before_arrival_is_prunable(srv) -> None:
    client, _, _ = srv
    client.post("/jobs/00000000aaaa/cancel", headers=AUTH)
    job = server.S.jobs["00000000aaaa"]
    assert job.cancel.is_set() and job.finished is not None
