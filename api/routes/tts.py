"""POST /v1/tts: validation, cache, queue, synthesis as a job, streaming."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .. import engines as engine_choice
from .. import lexicon, state
from ..access import AccessDenied, caller, require_consent, require_use
from ..audio import SAMPLE_RATE, pcm16_to_wav
from ..auth import bearer_token, hash_key, require_api_key
from ..cache import AudioCache
from ..chunking import spoken_len
from ..common import denied
from ..config import SETTINGS
from ..encode import SPEED_MAX, SPEED_MIN, pcm16_to_mp3
from ..engine import (
    CHUNK_DONE,
    CURRENT_JOB_ID,
    ENGINE_CHOICE,
    ON_LOADED,
    REGISTRY,
    SYNTHESIS_CANCEL,
    EngineUnavailable,
    SynthesisCancelled,
)
from ..jobs import CANCEL_MESSAGES, JOBS, Job, JobExists, valid_job_id
from ..logging_config import logger
from ..metrics import METRICS
from ..prosody import (
    TURBO_CFG_EFFECTIVE,
    TURBO_EXAGGERATION_EFFECTIVE,
    ProsodySettings,
    resolve_prosody,
)
from ..rate_limit import SynthesisQueue
from ..reference_library import ClipStore
from ..text_pipeline import speech_plan
from ..voices import (
    get_voice,
    is_urdu,
)
from .health import record_language_result
from .jobs import cancel_job

router = APIRouter()

# How often an open request marks its job as watched (api/jobs.py watchdog).
WATCH_TOUCH_S = 5.0


class TTSRequest(BaseModel):
    voice_id: str = Field(..., description="A voice id from GET /v1/voices")
    # No max_length here: over-long text is a 400 (m1), not Pydantic's 422.
    # The limit is enforced in the endpoint from SETTINGS.max_chars (m6).
    text: str = Field(..., min_length=1)
    format: str = Field("wav", description="wav | mp3 (128k) | pcm16 (streamed)")
    # Prosody (human-voice work, 2026-10-30 — see api/prosody.py).
    # preset: default | natural | warm | firm. style is an alias for
    # preset (either may be sent, not two different values). Explicit
    # knobs override the preset. exaggeration / cfg_weight are
    # accepted, validated and logged, but Turbo IGNORES them —
    # the audible variation comes from temperature / top_p /
    # repetition_penalty. Response headers report that honestly.
    # Out-of-range knobs are Pydantic 422s; unknown preset is 400
    # invalid_preset (resolved in the endpoint, not by Pydantic).
    preset: str | None = Field(None, description="default | natural | warm | firm")
    style: str | None = Field(None, description="Alias for preset (deprecated, use preset)")
    exaggeration: float | None = Field(None, ge=0.0, le=1.0)
    cfg_weight: float | None = Field(None, ge=0.0, le=1.0)
    temperature: float | None = Field(None, ge=0.1, le=1.5)
    top_p: float | None = Field(None, ge=0.05, le=1.0)
    repetition_penalty: float | None = Field(None, ge=1.0, le=2.0)
    # Speaking speed of the finished audio, any engine (api/encode.py).
    speed: float | None = Field(None, ge=SPEED_MIN, le=SPEED_MAX)
    # Take number (2026-12-02): the engines sample, so each take differs.
    # Part of the cache key — take 2 is a NEW generation, not take 1 again.
    take: int = Field(1, ge=1, le=10)
    # Portal jobs (2026-12-07): a client-chosen id to poll progress and
    # cancel (GET /v1/jobs/{id}, POST /v1/jobs/{id}/cancel). Optional.
    job_id: str | None = Field(None, max_length=64)
    # Engine for this job (2026-12-07, "install many, use one at a time"):
    # GET /v1/engines lists them. Omitted = the language's default
    # (XPLOCLONE_ENGINE_EN / _UR). Never switched silently.
    engine: str | None = Field(None, max_length=40)


@router.post("/v1/tts")
async def text_to_speech(payload: TTSRequest, request: Request):  # type: ignore[no-untyped-def]
    started = time.monotonic()
    # Per-IP limit before auth (m5).
    client_ip = request.client.host if request.client else "unknown"
    ip_allowed, ip_retry = state.ip_limiter.allow(f"ip:{client_ip}")
    if not ip_allowed:
        return JSONResponse(
            status_code=429,
            content={
                "detail": {"code": "rate_limited", "message": "Too many requests from this IP."}
            },
            headers={"Retry-After": str(ip_retry)},
        )
    # Before anything that names a voice: an unauthenticated caller must not
    # learn which voices exist, or fill the metrics with made-up names
    # (audit 2026-12-23).
    require_api_key(request)
    if len(payload.text) > SETTINGS.max_chars:
        METRICS.record("any", "400", 0.0, error_code="text_too_long")
        raise HTTPException(
            status_code=400,
            detail={
                "code": "text_too_long",
                "message": f"Text exceeds {SETTINGS.max_chars} characters.",
            },
        )
    voice = get_voice(payload.voice_id)
    if voice is None:
        METRICS.record("unknown", "400", 0.0, error_code="unknown_voice")
        raise HTTPException(
            status_code=400,
            detail={
                "code": "unknown_voice",
                "message": f"Unknown voice_id: {payload.voice_id}. "
                "GET /v1/voices lists the voices you can use.",
            },
        )
    if payload.format not in ("wav", "mp3", "pcm16"):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "unsupported_format",
                "message": "format must be 'wav', 'mp3' or 'pcm16'.",
            },
        )
    # Prosody resolution: unknown preset / conflicting preset+style /
    # out-of-range knob (only reachable if Pydantic was bypassed) is a
    # 400 invalid_preset — never a 500, never a silent default.
    try:
        prosody = resolve_prosody(
            preset=payload.preset,
            style=payload.style,
            exaggeration=payload.exaggeration,
            cfg_weight=payload.cfg_weight,
            temperature=payload.temperature,
            top_p=payload.top_p,
            repetition_penalty=payload.repetition_penalty,
            speed=payload.speed,
        )
    except ValueError as exc:
        METRICS.record(payload.voice_id, "400", 0.0, error_code="invalid_preset")
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_preset", "message": str(exc)},
        ) from exc
    try:
        who = caller(request)
        require_use(voice, who)
        require_consent(voice)
    except AccessDenied as exc:
        METRICS.record(payload.voice_id, str(exc.status), 0.0, error_code=exc.code)
        return denied(exc)
    if payload.job_id is not None and not valid_job_id(payload.job_id):
        raise HTTPException(
            status_code=400, detail={"code": "bad_job_id", "message": "job_id: 8-64 hex/dash."}
        )
    try:
        engine_id = _resolve_engine(payload)
    except engine_choice.EngineChoiceError as exc:
        METRICS.record(payload.voice_id, "400", 0.0, error_code=exc.code)
        raise HTTPException(
            status_code=400, detail={"code": exc.code, "message": exc.message}
        ) from exc
    # Every later step of this request (labels, routing, library) reads it.
    ENGINE_CHOICE.set(engine_id if engine_id == engine_choice.QWEN_ID else None)
    # Rate-limit on the token hash (m5) — not on the full "Bearer …"
    # header, so "Bearer" vs "bearer" spellings share one bucket.
    token = bearer_token(request) or ""
    allowed, retry_after = state.rate_limiter.allow(hash_key(token))
    if not allowed:
        METRICS.record(payload.voice_id, "429", 0.0, error_code="rate_limited")
        return JSONResponse(
            status_code=429,
            content={
                "detail": {
                    "code": "rate_limited",
                    "message": "Rate limit exceeded (60 req/min per key).",
                }
            },
            headers={"Retry-After": str(retry_after)},
        )

    # Text pipeline (order matters): tag policy FIRST (raw text may
    # contain [laugh] etc. — whitelist for file generation, strip the
    # rest), then normalisation (numbers/dates/postcodes), then
    # humanize (line breaks -> sentence breaks, long sentences split).
    # humanize only inserts punctuation breaks; the words are unchanged.
    # speech_plan also applies the caller's pronunciation list and [pause].
    entries = await asyncio.to_thread(_pronunciations, who.username, payload.voice_id)
    chunks = speech_plan(payload.text, voice.language, entries)
    if not chunks:
        raise HTTPException(
            status_code=400,
            detail={"code": "empty_text", "message": "There is nothing to say in this text."},
        )
    # Identical-request cache: the cache stores PCM16; WAV is wrapped
    # from it on a hit. Cache key uses normalised text, so "Hello." and
    # "hello." (same after normalisation) share one entry — AND the
    # prosody fragment, so a "natural" request never gets a cached
    # "default" take.
    take_fragment = f"|take={payload.take}" if payload.take > 1 else ""
    # Engine + its pinned revision are part of the key (2026-12-07): a new
    # engine or new weights never serve audio made by the old ones.
    engine_fragment = f"|engine={engine_id}@{engine_choice.ENGINES[engine_id].revision[:12]}"
    # The recording in use, too: a job that began before the voice's recording
    # changed must not leave the old voice in the cache for the new one.
    reference_fragment = f"|ref={REGISTRY.reference_fingerprint(payload.voice_id)}"
    cache_key = AudioCache.key(
        payload.voice_id,
        "\n".join(chunks),
        "pcm16",  # what is stored; WAV / MP3 are made from it
        prosody.cache_fragment() + take_fragment + engine_fragment + reference_fragment,
    )
    cached_pcm = state.AUDIO_CACHE.get(cache_key)
    METRICS.record_cache(cached_pcm is not None)
    if cached_pcm is not None:
        latency_ms = (time.monotonic() - started) * 1000.0
        METRICS.record(payload.voice_id, "200", latency_ms, chars=len(payload.text))
        logger.info(
            "tts",
            extra={
                "fields": {
                    "voice_id": payload.voice_id,
                    "chars": len(payload.text),
                    "chunks": len(chunks),
                    "latency_ms": round(latency_ms, 1),
                    "cache": "hit",
                    "watermark": REGISTRY.watermark_label(payload.voice_id),
                    "preset": prosody.preset,
                    "exaggeration": prosody.exaggeration,
                    "cfg_weight": prosody.cfg_weight,
                    "temperature": prosody.temperature,
                }
            },
        )
        return await asyncio.to_thread(
            _audio_response, payload, cached_pcm, latency_ms, cache="hit", prosody=prosody,
            library_id=state.LIBRARY_IDS.get(cache_key),
        )  # fmt: skip
    queue = state.queue_for(payload.voice_id)
    engine_label = engine_id
    # Every generation is a job (2026-12-07): an id, real progress, Cancel.
    # A job_id from the portal means "watched": it survives a page reload
    # (the page polls it) and is cancelled when nobody polls it any more.
    try:
        job = JOBS.create(
            payload.job_id,
            who.username,
            payload.voice_id,
            engine_label,
            [spoken_len(c) for c in chunks],
            watched=bool(payload.job_id),
        )
    except JobExists as exc:
        old = exc.job
        if old.owner == who.username and old.stage in ("cancelled", "error"):
            # The same request sent twice: say how it ended, do not run again.
            return _job_response(old, None, None, started)
        return JSONResponse(
            status_code=409,
            content={"detail": {"code": "job_exists", "message": "That job id was already used."}},
        )
    snap = queue.snapshot()
    job.queue_position = int(snap["waiting"]) + (1 if snap["busy"] else 0)  # type: ignore[call-overload]
    job.queue_holder = snap["running"] if snap["busy"] else None  # type: ignore[assignment]
    logger.info(
        "job started",
        extra={
            "fields": {
                "job_id": job.job_id,
                "voice_id": payload.voice_id,
                "engine": engine_label,
                "chars": len(payload.text),
                "sentences": len(chunks),
                "owner": who.username,
            }
        },
    )
    acquired = await _acquire_or_cancel(
        queue, job, f"{payload.voice_id} ({len(payload.text)} chars)"
    )
    job.queue_position, job.queue_holder = None, None
    if acquired is None:  # cancelled while waiting
        return _cancelled_response(job, payload.voice_id, started)
    if not acquired:
        latency = (time.monotonic() - started) * 1000.0
        METRICS.record(payload.voice_id, "503", latency, error_code="engine_busy")
        JOBS.fail(job, "engine_busy", queue.busy_message())
        return JSONResponse(
            status_code=503,
            content={
                "detail": {
                    "code": "engine_busy",
                    # Says WHAT is running and for how long (2026-12-02).
                    "message": queue.busy_message(),
                    "job_id": job.job_id,
                }
            },
            headers={"Retry-After": "30"},
        )
    # While we waited, an identical request may have finished (e.g. the
    # owner clicked Generate again after a page reload): serve its result
    # instead of synthesising the same audio a second time.
    late_hit = state.AUDIO_CACHE.get(cache_key)
    if late_hit is not None:
        queue.release()
        latency_ms = (time.monotonic() - started) * 1000.0
        METRICS.record(payload.voice_id, "200", latency_ms, chars=len(payload.text))
        _finish_job(job, late_hit, payload, state.LIBRARY_IDS.get(cache_key))
        return await asyncio.to_thread(
            _audio_response, payload, late_hit, latency_ms, cache="hit", prosody=prosody,
            library_id=state.LIBRARY_IDS.get(cache_key), job_id=job.job_id,
        )  # fmt: skip
    # Per-sentence streaming (pcm16 only): validate the engine BEFORE
    # headers are sent, then stream chunk-by-chunk. WAV stays whole-file
    # because its header needs the total size up front.
    if payload.format == "pcm16" and SETTINGS.stream_per_sentence:
        JOBS.set_stage(job, "loading")
        try:
            await asyncio.to_thread(REGISTRY.ensure_loaded, payload.voice_id)
        except EngineUnavailable as exc:
            queue.release()
            latency = (time.monotonic() - started) * 1000.0
            METRICS.record(payload.voice_id, "503", latency, error_code=exc.code)
            JOBS.fail(job, exc.code, exc.reason)
            raise HTTPException(
                status_code=503,
                detail={"code": exc.code, "message": exc.reason},
            ) from exc
        # Streaming: the first sentence alone, so the first audio comes early.
        stream_chunks = speech_plan(
            payload.text, voice.language, entries, first_sentence_alone=True
        )
        job.sentence_chars = [spoken_len(c) for c in stream_chunks]
        return _streaming_pcm16_response(
            payload, stream_chunks, started, cache_key, prosody, queue, job
        )
    task = asyncio.create_task(_run_job(job, payload, chunks, prosody, queue, cache_key, started))
    watcher = asyncio.create_task(_watch_request(request, job))
    try:
        # shield: a dropped connection must not cancel a watched job (the
        # page reloads and picks it up again by its id).
        await asyncio.shield(task)
    finally:
        watcher.cancel()
    # (MP3 encoding runs here: off the event loop.)
    return await asyncio.to_thread(_job_response, job, payload, prosody, started)


def _pronunciations(owner: str, voice_id: str) -> list[lexicon.Entry]:
    lists = lexicon.get(Path(REGISTRY.ref_dir), owner)
    return lists["ur" if is_urdu(voice_id) else "en"]


def _resolve_engine(payload: TTSRequest) -> str:
    """The one engine this job uses. An explicit choice (or a non-built-in
    default from .env) is checked strictly: unknown / wrong language / not
    installed is a 400. The built-in defaults keep their own 503 messages
    (e.g. "The Urdu engine is not installed")."""
    lang = "ur" if is_urdu(payload.voice_id) else "en"
    default = engine_choice.default_for(lang)
    if payload.engine or default not in ("omnivoice", engine_choice.chatterbox_id()):
        engine_id = engine_choice.resolve(
            lang, payload.engine, REGISTRY.urdu.configured, REGISTRY.qwen.configured
        )
    else:
        engine_id = default
    if engine_id == engine_choice.QWEN_ID and _prosody_requested(payload):
        raise engine_choice.EngineChoiceError(
            "preset_not_supported",
            "Style presets and sampling knobs apply to Chatterbox only; "
            "Qwen3-TTS uses its own defaults. Remove them or choose Chatterbox.",
        )
    return engine_id


def _prosody_requested(payload: TTSRequest) -> bool:
    knobs = (payload.exaggeration, payload.cfg_weight, payload.temperature, payload.top_p,
             payload.repetition_penalty)  # fmt: skip
    presets = (payload.preset, payload.style)
    return any(k is not None for k in knobs) or any(p not in (None, "", "default") for p in presets)


async def _acquire_or_cancel(queue: SynthesisQueue, job: Job, label: str) -> bool | None:
    """Wait for the slot; None if the job was cancelled while waiting."""
    acquire = asyncio.ensure_future(queue.acquire(label))
    while not acquire.done():
        if job.cancel.is_set():
            acquire.cancel()
            try:
                await acquire
            except asyncio.CancelledError:
                return None
            if acquire.result():  # got the slot at the same moment: give it back
                queue.release()
            return None
        await asyncio.wait({acquire}, timeout=0.5)
    return acquire.result()


async def _watch_request(request: Request, job: Job) -> None:
    """While the HTTP request is open the job counts as watched. A plain API
    call (no job_id from the client) is cancelled when its client goes away,
    as before; a portal job keeps running for its polling page.

    ``receive()`` blocks until the client sends something, and after the
    body that is only the disconnect: so the job is touched on a timer while
    the connection is open, not per message (bug found on the real path
    2026-12-14: a connected API client's job was stopped as
    "nobody_watching" after 60 s)."""
    receive = asyncio.ensure_future(request.receive())
    try:
        while True:
            JOBS.touch(job)
            done, _ = await asyncio.wait({receive}, timeout=WATCH_TOUCH_S)
            if receive in done:
                if receive.result().get("type") == "http.disconnect":
                    if not job.watched:
                        cancel_job(job, "client_gone")
                    return
                receive = asyncio.ensure_future(request.receive())
    finally:
        receive.cancel()


async def _run_job(
    job: Job,
    payload: TTSRequest,
    chunks: list[str],
    prosody: ProsodySettings,
    queue: SynthesisQueue,
    cache_key: str,
    started: float,
) -> None:
    """Load, synthesise sentence by sentence, encode, keep. Never raises:
    the outcome is in the job (done / error / cancelled)."""
    voice_id = payload.voice_id

    def _chunk_done(index: int, chunk: str, pcm: bytes, seconds: float) -> None:
        audio_s = len(pcm) / 2 / SAMPLE_RATE
        JOBS.sentence_done(job, seconds, spoken_len(chunk), audio_s)
        logger.info(
            "sentence done",
            extra={
                "fields": {
                    "job_id": job.job_id,
                    "sentence": f"{index + 1}/{len(chunks)}",
                    "seconds": round(seconds, 1),
                    "audio_s": round(audio_s, 2),
                }
            },
        )

    tokens = (
        SYNTHESIS_CANCEL.set(job.cancel),
        CURRENT_JOB_ID.set(job.job_id),
        CHUNK_DONE.set(_chunk_done),
        ON_LOADED.set(lambda: JOBS.set_stage(job, "generating")),
    )
    try:
        # "loading" until the engine reports it is loaded (ON_LOADED).
        JOBS.set_stage(job, "loading")
        # Blocking engine work off the event loop (M2).
        result = await asyncio.to_thread(REGISTRY.synthesize, voice_id, chunks, prosody)
        JOBS.set_stage(job, "encoding")
        latency_ms = (time.monotonic() - started) * 1000.0
        METRICS.record(voice_id, "200", latency_ms, chars=len(payload.text))
        state.AUDIO_CACHE.put(cache_key, result.pcm16)
        library_id = await asyncio.to_thread(
            _save_to_library, payload, prosody, result.pcm16, latency_ms, cache_key
        )
        record_language_result(voice_id, ok=True)
        _finish_job(job, result.pcm16, payload, library_id)
        audio_s = len(result.pcm16) / 2 / SAMPLE_RATE
        logger.info(
            "job done",
            extra={
                "fields": {
                    "job_id": job.job_id,
                    "voice_id": voice_id,
                    "chars": len(payload.text),
                    "chunks": result.chunks,
                    "seconds": round(latency_ms / 1000.0, 1),
                    "audio_s": round(audio_s, 2),
                    "rtf": round(result.latency_ms / 1000.0 / audio_s, 2) if audio_s else None,
                    "watermark": result.watermark,
                    "preset": prosody.preset,
                }
            },
        )
    except SynthesisCancelled:
        _job_cancelled(job, voice_id, started)
    except EngineUnavailable as exc:
        latency = (time.monotonic() - started) * 1000.0
        METRICS.record(voice_id, "503", latency, error_code=exc.code)
        record_language_result(voice_id, ok=False, code=exc.code)
        JOBS.fail(job, exc.code, exc.reason)
        _log_job_error(job, exc.code, exc.reason)
    except Exception as exc:  # noqa: BLE001 — m10: never leak a stack trace
        latency = (time.monotonic() - started) * 1000.0
        METRICS.record(voice_id, "503", latency, error_code="synthesis_failed")
        logger.error(
            "synthesis failed",
            extra={"fields": {"voice_id": voice_id, "error": f"{type(exc).__name__}: {exc}"}},
        )
        record_language_result(voice_id, ok=False, code="synthesis_failed")
        JOBS.fail(job, "synthesis_failed", "Synthesis failed. Try again shortly.")
        _log_job_error(job, "synthesis_failed", "synthesis failed")
    finally:
        # One by one (not a loop over the tuple): each var has its own token
        # type; a zip loop made mypy flip between pass and fail.
        SYNTHESIS_CANCEL.reset(tokens[0])
        CURRENT_JOB_ID.reset(tokens[1])
        CHUNK_DONE.reset(tokens[2])
        ON_LOADED.reset(tokens[3])
        queue.release()


def _finish_job(job: Job, pcm16: bytes, payload: TTSRequest, library_id: str | None) -> None:
    job.library_id = library_id
    job.audio_s = len(pcm16) / 2 / SAMPLE_RATE
    job.sentences_done = job.sentences
    job.pcm = pcm16
    if job.watched:
        # Kept for a page that reloaded mid-generation (bounded, api/jobs.py).
        # Always a WAV: it is played by a page, also after a streamed job.
        job.audio = pcm16_to_wav(pcm16, SAMPLE_RATE)
    JOBS.set_stage(job, "done")


def _job_cancelled(job: Job, voice_id: str, started: float) -> None:
    reason = job.cancel_reason or "client_gone"
    latency = (time.monotonic() - started) * 1000.0
    if reason in ("sentence_timeout", "job_timeout"):
        # A timeout is an error the owner must see, not a quiet cancel.
        METRICS.record(voice_id, "504", latency, error_code=reason)
        record_language_result(voice_id, ok=False, code=reason)
        JOBS.fail(job, reason, CANCEL_MESSAGES[reason])
        _log_job_error(job, reason, CANCEL_MESSAGES[reason])
        return
    if reason == "client_gone":
        # Same metric as before jobs existed (a client that hung up).
        METRICS.record(voice_id, "499", latency, error_code="client_disconnected")
    else:
        # A cancelled job is neither a 200 nor a 503 (plan 2.1).
        METRICS.record(voice_id, "cancelled", latency, error_code="cancelled")
    JOBS.set_stage(job, "cancelled")
    logger.info(
        "job cancelled",
        extra={
            "fields": {
                "job_id": job.job_id,
                "reason": reason,
                "sentence": f"{job.sentences_done + 1}/{job.sentences}",
                "percent": job.percent(),
                "slot_freed": True,
            }
        },
    )


def _log_job_error(job: Job, code: str, message: str) -> None:
    logger.error(
        "job error",
        extra={
            "fields": {
                "job_id": job.job_id,
                "code": code,
                "reason": message,
                "sentence": f"{job.sentences_done + 1}/{job.sentences}",
                "slot_freed": True,
            }
        },
    )


def _cancelled_response(job: Job, voice_id: str, started: float) -> Response:
    _job_cancelled(job, voice_id, started)
    return _job_response(job, None, None, started)


def _job_response(
    job: Job, payload: TTSRequest | None, prosody: ProsodySettings | None, started: float
) -> Response:
    """The HTTP answer for a finished job."""
    if job.stage == "done" and payload is not None and prosody is not None and job.pcm:
        pcm16, job.pcm = job.pcm, None  # the response owns it now
        return _audio_response(
            payload,
            pcm16,
            (time.monotonic() - started) * 1000.0,
            cache="miss",
            prosody=prosody,
            library_id=job.library_id,
            job_id=job.job_id,
        )
    if job.stage == "cancelled":
        if job.cancel_reason == "client_gone":
            return Response(status_code=499)
        return JSONResponse(
            status_code=409,
            content={
                "detail": {
                    "code": "cancelled",
                    "message": CANCEL_MESSAGES.get(job.cancel_reason or "user", "Cancelled."),
                    "job_id": job.job_id,
                }
            },
        )
    code = job.error_code or "synthesis_failed"
    return JSONResponse(
        status_code=504 if code in ("sentence_timeout", "job_timeout") else 503,
        content={"detail": {"code": code, "message": job.error or code, "job_id": job.job_id}},
    )


def _prosody_headers(prosody: ProsodySettings) -> dict[str, str]:
    """Response headers that say what the preset actually did.

    Honest by construction: exaggeration / CFG are "false" on Turbo
    (verified from the chatterbox source — see api/prosody.py), so a client
    can never mistake a preset for a knob the engine honoured.
    """
    return {
        "X-XploClone-Preset": prosody.preset,
        "X-XploClone-Speed": f"{prosody.speed:.2f}",
        "X-Prosody-Exaggeration-Effective": str(TURBO_EXAGGERATION_EFFECTIVE).lower(),
        "X-Prosody-CFG-Effective": str(TURBO_CFG_EFFECTIVE).lower(),
    }


def _save_to_library(
    payload: TTSRequest,
    prosody: ProsodySettings,
    pcm16: bytes,
    latency_ms: float,
    cache_key: str,
) -> str | None:
    """Keep a new generation in the library (blocking file IO: run in a thread)."""
    if get_voice(payload.voice_id) is None:
        return None  # deleted while this was generating: keep nothing of it
    # selection.json only — not a full listing + migration per generation
    # (audit ND-P2-3).
    active_clip = ClipStore(REGISTRY.ref_dir).active_clip_id(payload.voice_id)
    item_id = state.LIBRARY.save(
        pcm16,
        SAMPLE_RATE,
        {
            "voice_id": payload.voice_id,
            "text": payload.text,
            "preset": prosody.preset,
            "speed": prosody.speed,
            "take": payload.take,
            "chars": len(payload.text),
            "latency_ms": round(latency_ms, 1),
            "engine": REGISTRY.engine_label(payload.voice_id),
            "watermark": REGISTRY.watermark_label(payload.voice_id),
            "reference_clip": active_clip,
        },
    )
    if item_id:
        state.LIBRARY_IDS[cache_key] = item_id
        while len(state.LIBRARY_IDS) > 256:
            state.LIBRARY_IDS.popitem(last=False)
    return item_id


def _audio_response(
    payload: TTSRequest,
    pcm16: bytes,
    latency_ms: float,
    cache: str,
    prosody: ProsodySettings,
    library_id: str | None = None,
    job_id: str | None = None,
) -> StreamingResponse:
    """Whole-file response (WAV, or pcm16 when streaming is off)."""
    if payload.format == "pcm16":
        body = pcm16
        media_type = "audio/L16; rate=24000"
        extension = "pcm16"
    elif payload.format == "mp3":
        body = pcm16_to_mp3(pcm16, SAMPLE_RATE)
        media_type = "audio/mpeg"
        extension = "mp3"
    else:
        body = pcm16_to_wav(pcm16, SAMPLE_RATE)
        media_type = "audio/wav"
        extension = "wav"

    def _stream() -> Iterator[bytes]:
        yield body

    return StreamingResponse(
        _stream(),
        media_type=media_type,
        headers={
            "X-XploClone-Voice": payload.voice_id,
            "X-XploClone-Chars": str(len(payload.text)),
            "X-XploClone-Latency-Ms": f"{latency_ms:.1f}",
            "X-Watermark": REGISTRY.watermark_label(payload.voice_id),
            "X-XploClone-Engine": REGISTRY.engine_label(payload.voice_id),
            "X-Cache": cache,
            "X-Take": str(payload.take),
            **({"X-Library-Id": library_id} if library_id else {}),
            **({"X-Job-Id": job_id} if job_id else {}),
            **_prosody_headers(prosody),
            "Content-Disposition": (
                f'attachment; filename="xploclone-{payload.voice_id}.{extension}"'
            ),
        },
    )


class StreamAborted(RuntimeError):
    """Raised mid-stream so the server aborts the chunked response (no final
    zero-length chunk). Clients then report an incomplete transfer instead of
    accepting truncated audio as a complete 200 (audit P1-8)."""


def _streaming_pcm16_response(
    payload: TTSRequest,
    chunks: list[str],
    started: float,
    cache_key: str,
    prosody: ProsodySettings,
    queue: SynthesisQueue,
    job: Job,
) -> StreamingResponse:
    """Per-sentence streaming response for pcm16.

    The queue slot is held until the stream finishes (released in the
    generator's finally), so a second request still waits its turn.
    The first chunk is sent after the first sentence is synthesised,
    not after the last one — that is the D4 fix. Total latency is
    recorded when the stream completes.
    """
    collected: list[bytes] = []

    async def _generate() -> AsyncIterator[bytes]:
        # Only a stream that delivered EVERY chunk is cached or counted
        # as a 200. A mid-stream engine failure (or a client hang-up)
        # leaves a truncated body; caching it would serve that truncated
        # audio as a full 200 cache hit to the next identical request.
        completed = False
        error_code: str | None = None
        # The job's cancel flag reaches into the model call (cancel_hooks)
        # and, for Urdu, into the Urdu service (job id).
        tokens = (SYNTHESIS_CANCEL.set(job.cancel), CURRENT_JOB_ID.set(job.job_id))
        JOBS.set_stage(job, "generating")
        try:
            for index, chunk in enumerate(chunks):
                if job.cancel.is_set():
                    error_code = "cancelled"
                    raise StreamAborted(error_code)
                chunk_started = time.monotonic()
                try:
                    pcm = await asyncio.to_thread(
                        REGISTRY.synthesize_one, payload.voice_id, chunk, prosody
                    )
                except SynthesisCancelled as exc:
                    error_code = "cancelled"
                    raise StreamAborted(error_code) from exc
                except EngineUnavailable as exc:
                    # Engine died mid-stream. The 200 status is already sent,
                    # so ABORT the chunked response (audit P1-8): the client
                    # sees an incomplete transfer, not a clean, short body.
                    error_code = exc.code
                    logger.error(
                        "streaming synthesis failed",
                        extra={"fields": {"voice_id": payload.voice_id, "error": exc.reason}},
                    )
                    raise StreamAborted(error_code) from exc
                except Exception as exc:  # noqa: BLE001 — same m10 rule
                    error_code = "synthesis_failed"
                    logger.error(
                        "streaming synthesis failed",
                        extra={
                            "fields": {
                                "voice_id": payload.voice_id,
                                "error": f"{type(exc).__name__}: {exc}",
                            }
                        },
                    )
                    raise StreamAborted(error_code) from exc
                JOBS.sentence_done(
                    job,
                    time.monotonic() - chunk_started,
                    spoken_len(chunk),
                    len(pcm) / 2 / SAMPLE_RATE,
                )
                logger.info(
                    "sentence done",
                    extra={
                        "fields": {
                            "job_id": job.job_id,
                            "sentence": f"{index + 1}/{len(chunks)}",
                            "seconds": round(time.monotonic() - chunk_started, 1),
                        }
                    },
                )
                collected.append(pcm)
                yield pcm
            completed = True
        finally:
            SYNTHESIS_CANCEL.reset(tokens[0])
            CURRENT_JOB_ID.reset(tokens[1])
            queue.release()
            latency_ms = (time.monotonic() - started) * 1000.0
            if completed:
                state.AUDIO_CACHE.put(cache_key, b"".join(collected))
                library_id = await asyncio.to_thread(
                    _save_to_library, payload, prosody, b"".join(collected), latency_ms, cache_key
                )
                METRICS.record(payload.voice_id, "200", latency_ms, chars=len(payload.text))
                record_language_result(payload.voice_id, ok=True)
                # Same ending as the whole-file path: library id, and the
                # audio kept for a page that reloaded (GET /v1/jobs/{id}/audio).
                _finish_job(job, b"".join(collected), payload, library_id)
                logger.info(
                    "job done",
                    extra={
                        "fields": {
                            "job_id": job.job_id,
                            "seconds": round(latency_ms / 1000.0, 1),
                            "audio_s": round(job.audio_s, 2),
                        }
                    },
                )
            elif error_code == "cancelled":
                _job_cancelled(job, payload.voice_id, started)
            elif error_code is not None:
                METRICS.record(payload.voice_id, "503", latency_ms, error_code=error_code)
                record_language_result(payload.voice_id, ok=False, code=error_code)
                JOBS.fail(job, error_code, "Synthesis failed mid-stream.")
                _log_job_error(job, error_code, "synthesis failed mid-stream")
            else:
                # Generator closed early: the client went away mid-stream.
                # Stop the sentence still running in the engine, too.
                cancel_job(job, "client_gone")
                METRICS.record(
                    payload.voice_id, "499", latency_ms, error_code="client_disconnected"
                )
                JOBS.set_stage(job, "cancelled")

    return StreamingResponse(
        _generate(),
        media_type="audio/L16; rate=24000",
        headers={
            "X-XploClone-Voice": payload.voice_id,
            "X-XploClone-Chars": str(len(payload.text)),
            "X-Watermark": REGISTRY.watermark_label(payload.voice_id),
            "X-XploClone-Engine": REGISTRY.engine_label(payload.voice_id),
            "X-Cache": "miss",
            "X-Streaming": "per-sentence",
            "X-Job-Id": job.job_id,
            **_prosody_headers(prosody),
            "Content-Disposition": f'attachment; filename="xploclone-{payload.voice_id}.pcm16"',
        },
    )
