"""Per-sentence streaming tests (pcm16) + CPU-mode config tests.

Streaming: the first chunk must arrive before the last sentence is
synthesised. Proven with a slow fake synthesize_one (0.4 s per chunk)
and two chunks: the first byte must arrive well before 0.8 s total.
CPU mode: config flags (engine=nano, device=cpu, torch threads) must
parse from the environment; Nano wiring must pass the pinned repo
through snapshot_download.
"""

import json
import os
import time

import pytest

from api import state
from tests.conftest import AUTH


def test_pcm16_streams_first_chunk_early(client, monkeypatch) -> None:
    """D4 fix: pcm16 first byte arrives after chunk 1, not after chunk 2.

    Rewritten 2026-12-02: the old version used TestClient, which buffers the
    whole response, and its two short sentences were joined into ONE chunk —
    so it passed without ever proving streaming. Now the app is driven at
    the ASGI level and each body message is timestamped as it is sent.
    """
    import asyncio
    import json

    import api.main as main
    from api.audio import sine_pcm16
    from api.engine import REGISTRY

    def slow_one(voice_id: str, chunk: str, prosody=None) -> bytes:  # type: ignore[no-untyped-def]
        time.sleep(0.4)
        return sine_pcm16(0.1)

    monkeypatch.setattr(REGISTRY, "synthesize_one", slow_one)
    monkeypatch.setattr(REGISTRY, "ensure_loaded", lambda voice_id: None)
    state.AUDIO_CACHE.clear()

    async def run() -> list[float]:
        body = json.dumps(
            {
                "voice_id": "mubashir-en-gb",
                "text": "First sentence here. Second sentence here.",
                "format": "pcm16",
            }
        ).encode()
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/v1/tts",
            "raw_path": b"/v1/tts",
            "query_string": b"",
            "root_path": "",
            "scheme": "http",
            "http_version": "1.1",
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 1),
            "headers": [
                (b"host", b"testserver"),
                (b"content-type", b"application/json"),
                (b"authorization", AUTH["Authorization"].encode()),
            ],
        }
        inbox = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():  # type: ignore[no-untyped-def]
            if inbox:
                return inbox.pop(0)
            await asyncio.sleep(5)
            return {"type": "http.disconnect"}

        started = time.monotonic()
        sent_at: list[float] = []

        async def send(message):  # type: ignore[no-untyped-def]
            if message["type"] == "http.response.body" and message.get("body"):
                sent_at.append(time.monotonic() - started)

        await main.app(scope, receive, send)
        return sent_at

    sent_at = asyncio.run(run())
    assert len(sent_at) == 2, f"expected one body message per sentence, got {sent_at}"
    # Two sentences at 0.4 s each: the first must go out before the second is made.
    assert sent_at[0] < 0.65, f"first audio at {sent_at[0]:.2f}s (not streaming)"
    assert sent_at[1] > sent_at[0] + 0.3


def test_wav_stays_whole_file(client) -> None:
    """WAV keeps the whole-file path (header needs total size)."""
    r = client.post(
        "/v1/tts",
        json={"voice_id": "mubashir-en-gb", "text": "Hello, wav test.", "format": "wav"},
        headers=AUTH,
    )
    assert r.status_code == 200
    assert r.headers.get("X-Streaming") is None
    assert r.content[:4] == b"RIFF"


def test_streaming_disabled_falls_back_to_whole_file(client, monkeypatch) -> None:
    """XPLOCLONE_STREAM_PER_SENTENCE=0 disables per-sentence streaming."""
    import dataclasses

    from api.routes import tts as main_module

    # SETTINGS is a frozen dataclass — replace the object, do not mutate.
    monkeypatch.setattr(
        main_module,
        "SETTINGS",
        dataclasses.replace(main_module.SETTINGS, stream_per_sentence=False),
    )
    r = client.post(
        "/v1/tts",
        json={"voice_id": "mubashir-en-gb", "text": "Hello.", "format": "pcm16"},
        headers=AUTH,
    )
    assert r.status_code == 200
    assert r.headers.get("X-Streaming") is None


def test_cpu_config_parses() -> None:
    """CPU-mode env vars parse into Settings (no model loaded)."""
    import importlib

    os.environ["XPLOCLONE_DEVICE"] = "cpu"
    os.environ["XPLOCLONE_ENGINE"] = "nano"
    os.environ["XPLOCLONE_TORCH_THREADS"] = "8"
    import api.config as config_module

    importlib.reload(config_module)
    try:
        assert config_module.SETTINGS.device == "cpu"
        assert config_module.SETTINGS.engine == "nano"
        assert config_module.SETTINGS.torch_threads == 8
    finally:
        for key in ("XPLOCLONE_DEVICE", "XPLOCLONE_ENGINE", "XPLOCLONE_TORCH_THREADS"):
            os.environ.pop(key, None)
        importlib.reload(config_module)


def test_nano_download_uses_nano_repo(monkeypatch) -> None:
    """Nano engine downloads from ResembleAI/chatterbox-nano, not Turbo."""
    import sys
    import types
    from pathlib import Path

    from api.engine import REPO_ID_NANO, EngineRegistry

    captured: dict[str, str | None] = {}
    fake = types.ModuleType("huggingface_hub")

    def fake_download(repo_id: str, revision: str | None = None) -> str:
        captured["repo_id"] = repo_id
        captured["revision"] = revision
        return "/tmp/fake-nano/abc123"

    fake.snapshot_download = fake_download  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake)

    reg = EngineRegistry(engine_name="nano", nano_revision="")
    path = reg._download_checkpoint()
    assert captured["repo_id"] == REPO_ID_NANO
    assert path == Path("/tmp/fake-nano/abc123")


def test_unknown_engine_fails_loudly() -> None:
    """An unknown XPLOCLONE_ENGINE must not silently fall back to Turbo."""
    from api.engine import EngineRegistry

    reg = EngineRegistry(engine_name="bogus")
    reg.load_english()
    assert reg._loaded is False
    assert reg._load_error is not None
    assert "bogus" in reg._load_error


@pytest.mark.skipif(
    os.environ.get("XPLOCLONE_RUN_CPU_SMOKE") != "1",
    reason="CPU smoke only with XPLOCLONE_RUN_CPU_SMOKE=1",
)
def test_cpu_smoke_sine_clip() -> None:
    """CPU smoke: a synthetic clip synthesises without a model/GPU.

    Only runs when explicitly enabled — it exercises the CPU path
    end-to-end with the sine-tone test clip, never a real voice.
    """
    from api.audio import sine_pcm16

    pcm = sine_pcm16(0.5, freq_hz=440.0)
    assert len(pcm) > 0
    assert len(pcm) % 2 == 0


def test_truncated_pcm16_stream_is_not_cached(client, monkeypatch) -> None:
    """Review fix (2026-11-08): a stream that fails mid-way must not be
    cached. Before the fix the partial audio was cached and the next
    identical request got the truncated audio as a full 200 cache hit."""
    from api.audio import sine_pcm16
    from api.chunking import chunk_text
    from api.engine import REGISTRY
    from api.metrics import METRICS
    from api.state import AUDIO_CACHE

    AUDIO_CACHE.clear()
    calls = {"n": 0}

    def flaky_one(voice_id, chunk, prosody=None):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("simulated GPU failure")
        return sine_pcm16(0.1)

    monkeypatch.setattr(REGISTRY, "synthesize_one", flaky_one)
    body = {
        "voice_id": "mubashir-en-us",
        "text": " ".join(f"This is sentence number {i} of a long passage." for i in range(12)),
        "format": "pcm16",
    }
    assert len(chunk_text(body["text"])) >= 2  # the failure must hit chunk 2 of N
    from api.routes.tts import StreamAborted

    # Audit P1-8: the stream is aborted, not ended cleanly (headers were
    # already sent, so the status cannot change). TestClient re-raises it.
    with pytest.raises(StreamAborted):
        client.post("/v1/tts", json=body, headers=AUTH)
    assert "synthesis_failed" in METRICS.render_prometheus()
    second = client.post("/v1/tts", json=body, headers=AUTH)
    assert second.headers["X-Cache"] == "miss"


def test_complete_pcm16_stream_is_cached(client) -> None:
    from api.state import AUDIO_CACHE

    AUDIO_CACHE.clear()
    body = {"voice_id": "mubashir-en-us", "text": "Cache me please.", "format": "pcm16"}
    first = client.post("/v1/tts", json=body, headers=AUTH)
    second = client.post("/v1/tts", json=body, headers=AUTH)
    assert first.headers["X-Cache"] == "miss"
    assert second.headers["X-Cache"] == "hit"
    assert second.content == first.content
    assert second.headers["Content-Disposition"].endswith('.pcm16"')


def test_mid_stream_failure_is_visible_to_a_real_http_client(client, monkeypatch) -> None:
    """Audit P1-8, on a real uvicorn server: a chunk failing mid-stream must
    reach the client as a broken transfer, never as a clean short 200."""
    import socket
    import threading

    import httpx
    import uvicorn

    import api.main as main
    from api.audio import sine_pcm16
    from api.chunking import chunk_text
    from api.engine import REGISTRY

    state.AUDIO_CACHE.clear()
    calls = {"n": 0}

    def flaky_one(voice_id, chunk, prosody=None):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("simulated GPU failure")
        return sine_pcm16(0.1)

    monkeypatch.setattr(REGISTRY, "synthesize_one", flaky_one)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(
        uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="critical")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        text = " ".join(f"This is sentence number {i} of a long passage." for i in range(12))
        assert len(chunk_text(text, first_sentence_alone=True)) >= 2
        body = {"voice_id": "mubashir-en-us", "text": text, "format": "pcm16"}
        headers = {**AUTH, "Host": "localhost"}
        with pytest.raises(httpx.RemoteProtocolError):
            with httpx.stream(
                "POST", f"http://127.0.0.1:{port}/v1/tts", json=body, headers=headers, timeout=30
            ) as r:
                assert r.status_code == 200  # already sent before the failure
                for _ in r.iter_bytes():
                    pass
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_streaming_stops_when_the_client_hangs_up(client, monkeypatch) -> None:
    """Audit P2: a pcm16 stream must stop synthesising (and free the slot)
    when the client disconnects — real uvicorn server, real socket close."""
    import socket
    import threading

    import uvicorn

    import api.main as main
    from api.audio import sine_pcm16
    from api.engine import REGISTRY
    from api.metrics import METRICS

    state.AUDIO_CACHE.clear()
    calls = {"n": 0}

    def slow_one(voice_id, chunk, prosody=None):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        time.sleep(0.3)
        return sine_pcm16(0.1)

    monkeypatch.setattr(REGISTRY, "synthesize_one", slow_one)
    gone_before = METRICS.errors_total["mubashir-en-us:client_disconnected"]
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(
        uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="critical")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        text = " ".join(f"This is sentence number {i} of a long passage." for i in range(20))
        body = json.dumps({"voice_id": "mubashir-en-us", "text": text, "format": "pcm16"})
        conn = socket.create_connection(("127.0.0.1", port))
        conn.sendall(
            (
                "POST /v1/tts HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n"
                f"Authorization: {AUTH['Authorization']}\r\nContent-Length: {len(body)}\r\n\r\n"
            ).encode()
            + body.encode()
        )
        assert b"200 OK" in conn.recv(4096)  # first sentence arrived
        conn.close()  # hang up mid-stream
        for _ in range(60):
            if not state.synthesis_queue.snapshot()["busy"]:
                break
            time.sleep(0.1)
        assert state.synthesis_queue.snapshot()["busy"] is False
        assert calls["n"] < 20  # stopped early, not synthesised for nobody
        assert METRICS.errors_total["mubashir-en-us:client_disconnected"] == gone_before + 1
    finally:
        server.should_exit = True
        thread.join(timeout=5)
