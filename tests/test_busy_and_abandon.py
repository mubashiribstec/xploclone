"""Single synthesis slot on a slow CPU (owner's VM, 2026-12-02): a second
request failed after 30 s with "queue is full or timed out", abandoned work
kept the slot, and a retry re-synthesised the same audio."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import types

from api.audio import sine_pcm16
from api.engine import REGISTRY, EngineRegistry
from api.rate_limit import SynthesisQueue
from tests.conftest import AUTH

LONG = " ".join(f"This is sentence number {i} of a rather long passage of text." for i in range(30))


def test_busy_message_names_the_running_job() -> None:
    async def scenario() -> tuple[str, dict[str, object], dict[str, object]]:
        q = SynthesisQueue(max_waiters=2, timeout_s=0.05)
        assert await q.acquire("mubashir-ur (75 chars)")
        assert not await q.acquire("mubashir-en-us (10 chars)")  # times out
        msg, snap = q.busy_message(), q.snapshot()
        q.release()
        return msg, snap, q.snapshot()

    msg, busy, idle = asyncio.run(scenario())
    assert "mubashir-ur (75 chars)" in msg and "running for" in msg
    assert busy["busy"] is True and busy["running"] == "mubashir-ur (75 chars)"
    assert idle["busy"] is False and idle["running"] is None


def test_identical_request_waiting_for_the_slot_reuses_the_result(client, monkeypatch) -> None:
    from api.main import AUDIO_CACHE

    AUDIO_CACHE.clear()
    calls = {"n": 0}

    def slow_synth(voice_id, chunks, prosody=None):  # type: ignore[no-untyped-def]
        from api.engine import SynthesisResult

        calls["n"] += 1
        time.sleep(0.6)
        return SynthesisResult(pcm16=sine_pcm16(0.2), chunks=len(chunks))

    monkeypatch.setattr(REGISTRY, "synthesize", slow_synth)
    body = {"voice_id": "mubashir-en-us", "text": "Same text twice, please."}
    results: list[object] = []

    def post() -> None:
        results.append(client.post("/v1/tts", json=body, headers=AUTH))

    first = threading.Thread(target=post)
    first.start()
    time.sleep(0.15)  # second click while the first is still synthesising
    post()
    first.join()
    statuses = sorted((r.status_code, r.headers.get("X-Cache")) for r in results)  # type: ignore[attr-defined]
    assert statuses == [(200, "hit"), (200, "miss")]
    assert calls["n"] == 1  # synthesised once, not twice


def test_client_gone_stops_between_chunks_and_frees_the_slot(client, monkeypatch) -> None:
    import api.main as main
    from api.chunking import chunk_text
    from api.metrics import METRICS

    main.AUDIO_CACHE.clear()
    done: list[str] = []

    def slow_one(voice_id, chunk, prosody=None):  # type: ignore[no-untyped-def]
        time.sleep(0.7)
        done.append(chunk)
        return sine_pcm16(0.1)

    monkeypatch.setattr(
        REGISTRY, "synthesize", types.MethodType(EngineRegistry.synthesize, REGISTRY)
    )
    monkeypatch.setattr(REGISTRY, "synthesize_one", slow_one)
    monkeypatch.setattr(REGISTRY, "_synthesise_one", slow_one)
    monkeypatch.setattr(REGISTRY, "ensure_loaded", lambda voice_id: None)
    n_chunks = len(chunk_text(LONG))
    assert n_chunks >= 4
    gone_before = METRICS.errors_total["mubashir-en-us:client_disconnected"]

    async def scenario() -> None:
        body = json.dumps({"voice_id": "mubashir-en-us", "text": LONG}).encode()
        scope = {
            "type": "http", "method": "POST", "path": "/v1/tts", "raw_path": b"/v1/tts",
            "query_string": b"", "root_path": "", "scheme": "http", "http_version": "1.1",
            "server": ("testserver", 80), "client": ("127.0.0.1", 1),
            "headers": [(b"host", b"testserver"), (b"content-type", b"application/json"),
                        (b"authorization", AUTH["Authorization"].encode())],
        }  # fmt: skip
        inbox = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():  # type: ignore[no-untyped-def]
            if inbox:
                return inbox.pop(0)
            return {"type": "http.disconnect"}  # the browser is already gone

        async def send(message):  # type: ignore[no-untyped-def]
            return None

        await main.app(scope, receive, send)

    asyncio.run(scenario())
    assert len(done) < n_chunks  # stopped early instead of finishing for nobody
    assert METRICS.errors_total["mubashir-en-us:client_disconnected"] == gone_before + 1
    assert main.synthesis_queue.snapshot()["busy"] is False
    assert (
        main.AUDIO_CACHE.get(main.AudioCache.key("mubashir-en-us", LONG, "wav", "")) is None
    )  # partial audio never cached


def test_a_long_urdu_job_does_not_block_english(client, monkeypatch) -> None:
    """Audit P1-7: Urdu and English have separate synthesis slots."""
    import api.main as main
    from api.engine import SynthesisResult

    main.AUDIO_CACHE.clear()
    finished: dict[str, float] = {}

    def synth(voice_id, chunks, prosody=None):  # type: ignore[no-untyped-def]
        time.sleep(1.5 if voice_id == "mubashir-ur" else 0.1)  # Urdu is slow on CPU
        return SynthesisResult(pcm16=sine_pcm16(0.1), chunks=len(chunks))

    monkeypatch.setattr(REGISTRY, "synthesize", synth)
    monkeypatch.setattr(REGISTRY, "ensure_loaded", lambda voice_id: None)
    started = time.monotonic()

    def post(voice: str, text: str) -> None:
        r = client.post("/v1/tts", json={"voice_id": voice, "text": text}, headers=AUTH)
        assert r.status_code == 200, r.text
        finished[voice] = time.monotonic() - started

    urdu = threading.Thread(target=post, args=("mubashir-ur", "سلام دوستو"))
    urdu.start()
    time.sleep(0.2)  # the Urdu job now holds its slot
    post("mubashir-en-us", "English should not wait for Urdu.")
    urdu.join()
    assert finished["mubashir-en-us"] < finished["mubashir-ur"]
    assert finished["mubashir-en-us"] < 1.0
    health = client.get("/health").json()["synthesis"]
    assert set(health) == {"english", "urdu"}


def test_an_extra_release_never_opens_a_second_slot() -> None:
    """Audit P2: an unmatched release() must not let two jobs run at once."""

    async def scenario() -> tuple[bool, bool]:
        q = SynthesisQueue(max_waiters=2, timeout_s=0.05)
        assert await q.acquire("one")
        q.release()
        q.release()  # bug elsewhere: released twice
        first = await q.acquire("a")
        second = await q.acquire("b")  # must time out: only ONE slot
        return first, second

    assert asyncio.run(scenario()) == (True, False)


def test_rate_limiter_memory_is_bounded(monkeypatch) -> None:
    from api.rate_limit import RateLimiter

    monkeypatch.setattr(RateLimiter, "MAX_KEYS", 50)
    rl = RateLimiter(per_min=5)
    for i in range(500):
        assert rl.allow(f"ip:{i}")[0]
    assert len(rl._hits) <= 50
    for _ in range(5):
        rl.allow("ip:busy")
    assert rl.allow("ip:busy") == (False, rl.allow("ip:busy")[1])  # still limited


def test_cpu_default_queue_wait_is_long_without_compose(monkeypatch) -> None:
    import runpy

    monkeypatch.delenv("XPLOCLONE_REQUEST_TIMEOUT_S", raising=False)
    monkeypatch.setenv("XPLOCLONE_DEVICE", "cpu")
    cfg = runpy.run_path("api/config.py")
    assert cfg["SETTINGS"].request_timeout_s == 900
    monkeypatch.setenv("XPLOCLONE_DEVICE", "cuda")
    assert runpy.run_path("api/config.py")["SETTINGS"].request_timeout_s == 30
