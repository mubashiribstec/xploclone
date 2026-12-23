"""Jobs: progress, ETA, cancel, watchdog, resume, readiness (2026-12-07).

Fake engines (no torch): a slow fake chunk synthesiser that checks the job's
cancel flag the way the real cancel hooks do, between "layers".
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
import types
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from api import state
from api.audio import sine_pcm16
from api.engine import REGISTRY, SYNTHESIS_CANCEL, EngineRegistry, SynthesisCancelled
from api.jobs import JOBS, Job, JobExists, JobStore, SpeedModel
from api.routes import health as health_route
from api.routes import jobs as jobs_route
from api.routes import tts as tts_route
from tests.conftest import AUTH

ADMIN = {**AUTH, "X-XploClone-Role": "admin"}
# Long enough for several chunks (the chunker packs sentences up to 400 chars).
TEXT = " ".join(f"This is sentence number {i} of a rather long passage of text." for i in range(30))


def _slow_engine(monkeypatch, seconds_per_chunk: float = 0.6, layers: int = 12):  # type: ignore[no-untyped-def]
    """Patch the engine: real synthesize/stream loop, fake per-chunk model
    call that checks the cancel flag between 'layers' (like cancel_hooks)."""

    state.AUDIO_CACHE.clear()
    done: list[str] = []

    def one(voice_id, chunk, prosody=None):  # type: ignore[no-untyped-def]
        event = SYNTHESIS_CANCEL.get()
        for _ in range(layers):
            if event is not None and event.is_set():
                raise SynthesisCancelled(voice_id)
            time.sleep(seconds_per_chunk / layers)
        done.append(chunk)
        return sine_pcm16(0.2)

    monkeypatch.setattr(
        REGISTRY, "synthesize", types.MethodType(EngineRegistry.synthesize, REGISTRY)
    )
    monkeypatch.setattr(REGISTRY, "_synthesise_one", one)
    monkeypatch.setattr(REGISTRY, "synthesize_one", one)
    monkeypatch.setattr(REGISTRY, "ensure_loaded", lambda voice_id: None)
    return done


def _job_id() -> str:
    return uuid.uuid4().hex


# ── unit: job model ─────────────────────────────────────────────────────────


def test_progress_is_real_and_never_100_on_failure() -> None:
    store = JobStore()
    job = store.create(None, "admin", "mubashir-en-us", "e", [10, 30], watched=False)
    store.set_stage(job, "generating")
    assert job.percent() == 0.0
    job.inner_fraction = 0.5  # engine-reported progress inside sentence 1
    assert job.percent() == pytest.approx(12.5)
    store.sentence_done(job, 1.0, 10, 0.5)
    assert job.percent() == 25.0
    store.fail(job, "synthesis_failed", "x")
    assert job.percent() == 25.0  # keeps its last real value
    store.set_stage(job, "done")
    assert job.percent() == 100.0


def test_eta_uses_this_hosts_measured_speed() -> None:
    speed = SpeedModel()
    store = JobStore()
    store.speed = speed
    job = store.create(None, "admin", "v", "eng", [20, 20], watched=False)
    assert speed.eta_s(job) is None  # "estimating" until measured
    store.sentence_done(job, 10.0, 20, 1.0)  # 0.5 s per char on this host
    assert speed.eta_s(job) == pytest.approx(10.0)


def test_sentence_timeout_scales_with_length_and_measured_speed() -> None:
    speed = SpeedModel()
    base = speed.sentence_timeout_s("eng", 1)
    assert speed.sentence_timeout_s("eng", 1000) > base  # longer sentence, longer limit
    speed.observe("eng", 100.0, 10)  # 10 s/char measured
    assert speed.sentence_timeout_s("eng", 100) == pytest.approx(4 * 10.0 * 100)


def test_watchdog_cancels_stuck_and_unwatched_jobs(monkeypatch) -> None:
    store = JobStore()
    stuck = store.create(None, "admin", "v", "eng", [10], watched=False)
    store.set_stage(stuck, "generating")
    monkeypatch.setattr(store.speed, "sentence_timeout_s", lambda engine, chars: 5.0)
    assert stuck.sentence_started is not None
    acted = store.check_once(now_mono=stuck.sentence_started + 6.0)
    assert (stuck.job_id, "sentence_timeout") in acted
    assert stuck.cancel.is_set() and stuck.cancel_reason == "sentence_timeout"

    abandoned = store.create(None, "admin", "v", "eng", [10], watched=True)
    acted = store.check_once(now_mono=abandoned.last_seen + 3600)
    assert (abandoned.job_id, "nobody_watching") in acted


# ── API: portal jobs ────────────────────────────────────────────────────────


async def _start_and_poll(body: dict[str, object], headers: dict[str, str], action=None):  # type: ignore[no-untyped-def]
    import api.main as main

    transport = ASGITransport(app=main.app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        task = asyncio.create_task(ac.post("/v1/tts", json=body, headers=headers))
        seen: list[dict[str, object]] = []
        for _ in range(60):
            await asyncio.sleep(0.25)
            r = await ac.get(f"/v1/jobs/{body['job_id']}", headers=headers)
            if r.status_code == 200:
                seen.append(r.json())
                if action is not None and await action(ac, seen[-1]):
                    action = None
            if task.done():
                break
        resp = await task
        after = await ac.get(f"/v1/jobs/{body['job_id']}", headers=headers)
        return resp, seen, after.json()


def test_portal_job_reports_progress_sentence_by_sentence(client, monkeypatch) -> None:
    _slow_engine(monkeypatch)
    jid = _job_id()
    body = {"voice_id": "mubashir-en-us", "text": TEXT, "job_id": jid}
    resp, seen, final = asyncio.run(_start_and_poll(body, ADMIN))
    assert resp.status_code == 200 and resp.headers["X-Job-Id"] == jid
    stages = {s["stage"] for s in seen}
    assert "generating" in stages
    percents = [s["percent"] for s in seen if s["stage"] == "generating"]
    assert percents == sorted(percents) and max(percents) < 100
    assert final["stage"] == "done" and final["percent"] == 100.0
    assert final["sentences_done"] == final["sentences"] >= 4
    assert any(s["eta_s"] is not None for s in seen[1:])  # measured after sentence 1


def test_cancel_stops_the_job_frees_the_slot_and_the_next_job_runs(client, monkeypatch) -> None:
    from api.metrics import METRICS

    done = _slow_engine(monkeypatch, seconds_per_chunk=1.2)
    before = METRICS.errors_total["mubashir-en-us:cancelled"]
    jid = _job_id()

    async def cancel_once_generating(ac, status):  # type: ignore[no-untyped-def]
        if status["stage"] == "generating":
            r = await ac.post(f"/v1/jobs/{jid}/cancel", headers=ADMIN)
            assert r.status_code == 200
            return True
        return False

    body = {"voice_id": "mubashir-en-us", "text": TEXT, "job_id": jid}
    t0 = time.monotonic()
    resp, _seen, final = asyncio.run(_start_and_poll(body, ADMIN, cancel_once_generating))
    assert time.monotonic() - t0 < 4.0  # stopped inside the first chunk, not after 4
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "cancelled"
    assert final["stage"] == "cancelled" and final["percent"] < 100
    assert len(done) < 4
    assert state.synthesis_queue.snapshot()["busy"] is False  # slot freed
    assert METRICS.errors_total["mubashir-en-us:cancelled"] == before + 1
    # The next generation works at once.
    _slow_engine(monkeypatch, seconds_per_chunk=0.05)
    ok = client.post("/v1/tts", json={"voice_id": "mubashir-en-us", "text": "Hi."}, headers=ADMIN)
    assert ok.status_code == 200


def test_cancel_while_queued(client, monkeypatch) -> None:
    import api.main as main
    from api.rate_limit import SynthesisQueue

    _slow_engine(monkeypatch)
    # A fresh queue: the shared one is bound to an earlier test's event loop.
    monkeypatch.setattr(state, "synthesis_queue", SynthesisQueue(max_waiters=5, timeout_s=30))

    async def scenario() -> tuple[int, str]:
        await state.synthesis_queue.acquire("someone else")
        try:
            transport = ASGITransport(app=main.app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
                jid = _job_id()
                body = {"voice_id": "mubashir-en-us", "text": TEXT, "job_id": jid}
                task = asyncio.create_task(ac.post("/v1/tts", json=body, headers=ADMIN))
                await asyncio.sleep(0.3)
                status = (await ac.get(f"/v1/jobs/{jid}", headers=ADMIN)).json()
                assert status["stage"] == "queued" and status["queue"]["position"] >= 1
                await ac.post(f"/v1/jobs/{jid}/cancel", headers=ADMIN)
                resp = await task
                return resp.status_code, (await ac.get(f"/v1/jobs/{jid}", headers=ADMIN)).json()[
                    "stage"
                ]
        finally:
            state.synthesis_queue.release()

    status, stage = asyncio.run(scenario())
    assert status == 409 and stage == "cancelled"
    assert state.synthesis_queue.snapshot()["busy"] is False


def test_a_job_is_private_to_its_owner(client, monkeypatch) -> None:
    _slow_engine(monkeypatch, seconds_per_chunk=0.05)
    jid = _job_id()
    r = client.post(
        "/v1/tts", json={"voice_id": "mubashir-en-us", "text": "Hi.", "job_id": jid}, headers=ADMIN
    )
    assert r.status_code == 200
    import api.users as users

    monkeypatch.setattr(users, "exists", lambda name: name == "ali")
    import api.access as access

    monkeypatch.setattr(access, "member_exists", lambda name: name == "ali")
    other = {**AUTH, "X-XploClone-Role": "member", "X-XploClone-User": "ali"}
    assert client.get(f"/v1/jobs/{jid}", headers=other).status_code == 404
    assert client.post(f"/v1/jobs/{jid}/cancel", headers=other).status_code == 404


def test_reloaded_page_gets_the_finished_audio(client, monkeypatch) -> None:
    _slow_engine(monkeypatch, seconds_per_chunk=0.05)
    jid = _job_id()
    r = client.post(
        "/v1/tts", json={"voice_id": "mubashir-en-us", "text": "Hi there.", "job_id": jid},
        headers=ADMIN,
    )  # fmt: skip
    assert r.status_code == 200
    audio = client.get(f"/v1/jobs/{jid}/audio", headers=ADMIN)
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"


def test_running_jobs_are_listed_for_resume(client, monkeypatch) -> None:
    import api.main as main

    _slow_engine(monkeypatch, seconds_per_chunk=0.8)

    async def scenario() -> list[str]:
        transport = ASGITransport(app=main.app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            jid = _job_id()
            body = {"voice_id": "mubashir-en-us", "text": TEXT, "job_id": jid}
            task = asyncio.create_task(ac.post("/v1/tts", json=body, headers=ADMIN))
            await asyncio.sleep(0.4)
            running = (await ac.get("/v1/jobs", headers=ADMIN)).json()["jobs"]
            await ac.post(f"/v1/jobs/{jid}/cancel", headers=ADMIN)
            await task
            return [j["job_id"] for j in running if j["job_id"] == jid]

    assert len(asyncio.run(scenario())) == 1


def test_sentence_timeout_is_an_error_and_frees_the_slot(client, monkeypatch) -> None:
    _slow_engine(monkeypatch, seconds_per_chunk=8.0, layers=80)
    monkeypatch.setattr(JOBS.speed, "sentence_timeout_s", lambda engine, chars: 0.5)
    t0 = time.monotonic()
    r = client.post("/v1/tts", json={"voice_id": "mubashir-en-us", "text": TEXT}, headers=ADMIN)
    assert time.monotonic() - t0 < 6.0  # watchdog (2 s period) + one layer
    assert r.status_code == 504
    assert r.json()["detail"]["code"] == "sentence_timeout"
    assert state.synthesis_queue.snapshot()["busy"] is False


def test_bad_job_id_is_refused(client) -> None:
    r = client.post(
        "/v1/tts", json={"voice_id": "mubashir-en-us", "text": "Hi.", "job_id": "../x"},
        headers=ADMIN,
    )  # fmt: skip
    assert r.status_code == 400


def test_readiness_is_per_language(client, monkeypatch) -> None:
    monkeypatch.setattr(REGISTRY, "_loaded", True)
    monkeypatch.setattr(REGISTRY, "_loading", False)
    monkeypatch.setattr(REGISTRY, "_load_error", None)
    health_route.LANG_RESULTS["en"].clear()
    health_route.LANG_RESULTS["ur"].clear()
    h = client.get("/health").json()
    assert h["status"] == "ok"  # liveness
    assert h["readiness"]["en"]["ready"] is True
    assert h["readiness"]["ur"] == {"ready": False, "reason": "Urdu engine not installed"}

    class Unreachable:
        configured = True
        last_health: dict[str, object] = {}

        def state(self, max_age_s: float = 3.0) -> str:
            return "unreachable"

    monkeypatch.setattr(REGISTRY, "urdu", Unreachable())
    h = client.get("/health").json()
    assert h["readiness"]["ur"]["ready"] is False
    assert "cannot reach" in h["readiness"]["ur"]["reason"]
    health_route.record_language_result("mubashir-en-us", ok=False, code="sentence_timeout")
    assert client.get("/health").json()["readiness"]["en"]["ready"] is False
    health_route.record_language_result("mubashir-en-us", ok=True)
    assert client.get("/health").json()["readiness"]["en"]["ready"] is True


def test_cancel_of_an_urdu_job_reaches_the_urdu_service(monkeypatch) -> None:
    cancelled: list[str] = []

    class FakeUrdu:
        configured = True

        def cancel(self, job_id: str) -> bool:
            cancelled.append(job_id)
            return True

    monkeypatch.setattr(REGISTRY, "urdu", FakeUrdu())
    job = JOBS.create(None, "admin", "mubashir-ur", "omnivoice", [10], watched=False)
    assert jobs_route.cancel_job(job, "user")
    for _ in range(50):
        if cancelled:
            break
        time.sleep(0.02)
    assert cancelled == [job.job_id]


def test_job_dataclass_defaults() -> None:
    job = Job(job_id="abcdef12", owner="a", voice_id="v", engine="e", chars=0, sentence_chars=[0])
    assert isinstance(job.cancel, threading.Event)
    assert job.public(SpeedModel())["stage"] == "queued"


def test_open_request_keeps_job_watched(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Regression (real path 2026-12-14): after the body, receive() blocks
    until disconnect, so the watcher must touch the job on a timer. A client
    that stays connected must never be cancelled as "nobody_watching"."""

    monkeypatch.setattr(tts_route, "WATCH_TOUCH_S", 0.05)
    job = JobStore().create(
        job_id=uuid.uuid4().hex,
        owner="admin",
        voice_id="mubashir-en-us",
        engine="x",
        sentence_chars=[1],
        watched=True,
    )

    async def run() -> tuple[float, bool]:
        gone = asyncio.Event()

        async def receive() -> dict[str, str]:
            await gone.wait()
            return {"type": "http.disconnect"}

        request = types.SimpleNamespace(receive=receive)
        job.last_seen = 0.0
        task = asyncio.create_task(tts_route._watch_request(request, job))  # type: ignore[arg-type]
        await asyncio.sleep(0.3)
        seen = job.last_seen
        gone.set()
        await asyncio.wait_for(task, 1.0)
        return seen, job.cancel.is_set()

    seen, cancelled = asyncio.run(run())
    assert time.monotonic() - seen < 0.2  # touched while connected
    assert not cancelled  # a watched job is not cancelled on disconnect


def test_job_timeout_counts_from_leaving_the_queue_and_scales(monkeypatch) -> None:
    """Audit 2026-12-14: queue waiting does not count against the whole-job
    cap, and a long text at this host's normal speed is not a timeout."""
    import api.jobs as jobs_mod

    monkeypatch.setattr(
        jobs_mod,
        "SETTINGS",
        types.SimpleNamespace(**{**vars(jobs_mod.SETTINGS), "job_timeout_s": 100}),
    )
    store = JobStore()
    waiting = store.create(None, "admin", "v", "eng", [10], watched=False)
    waiting.created -= 10_000  # waited a long time in the queue
    assert store.check_once() == []  # still queued: not a job timeout
    store.set_stage(waiting, "loading")
    assert store.check_once() == []  # just left the queue
    waiting.run_since = time.time() - 101
    assert (waiting.job_id, "job_timeout") in store.check_once()

    # Measured 10 s per character: a 1,000-character text may run ~3x that.
    long = store.create(None, "admin", "v", "slow", [1000], watched=False)
    store.speed.observe("slow", 100.0, 10)
    assert store.job_timeout_s(long) == 30_000.0
    store.set_stage(long, "loading")
    long.run_since = time.time() - 5_000
    assert all(jid != long.job_id for jid, _ in store.check_once())


# ── one id is one job (2026-12-23) ──────────────────────────────────────────


@pytest.mark.parametrize("fmt", ["wav", "pcm16"])
def test_a_cancelled_job_sent_again_stays_cancelled(monkeypatch, fmt) -> None:  # type: ignore[no-untyped-def]
    """A browser resends a request whose connection broke before the first
    byte: Cancel during a streamed first sentence started the job over."""

    async def scenario() -> None:
        done = _slow_engine(monkeypatch)
        body = {"voice_id": "mubashir-en-us", "text": TEXT, "format": fmt, "job_id": _job_id()}

        async def cancel(ac, seen):  # type: ignore[no-untyped-def]
            await ac.post(f"/v1/jobs/{body['job_id']}/cancel", headers=ADMIN)
            return True

        # How the broken stream surfaces depends on the client; the job must end.
        with contextlib.suppress(Exception):
            await _start_and_poll(body, ADMIN, cancel)
        spoken = len(done)
        import api.main as main

        async with AsyncClient(
            transport=ASGITransport(app=main.app), base_url="http://testserver"
        ) as ac:
            again = await ac.post("/v1/tts", json=body, headers=ADMIN)
            job = (await ac.get(f"/v1/jobs/{body['job_id']}", headers=ADMIN)).json()
        assert again.status_code == 409
        assert again.json()["detail"]["code"] == "cancelled"
        assert job["stage"] == "cancelled"
        assert len(done) == spoken, "nothing more was spoken"

    asyncio.run(scenario())


def test_a_used_job_id_is_refused_whatever_became_of_it() -> None:
    store = JobStore()
    job = store.create("a" * 32, "admin", "v", "eng", [10], watched=True)
    for stage in ("generating", "done", "error"):
        store.set_stage(job, stage)
        with pytest.raises(JobExists):
            store.create("a" * 32, "admin", "v", "eng", [10], watched=True)
