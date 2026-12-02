"""XploClone API — FastAPI, Phase 1 (English MVP).

Endpoints (PLAN-v2 §6.1):
- GET  /health      — liveness + readiness + engine status. Public.
- GET  /metrics     — Prometheus text. Public (no secrets in it).
- GET  /v1/voices   — the 3 hardcoded voices with loaded/unavailable. Public.
- POST /v1/tts      — Bearer API key required. Streams 24 kHz WAV.

Error contract (never silent fallback):
- 400 unknown voice_id / text empty / text > max chars / bad format /
  unknown preset (invalid_preset). 422 out-of-range prosody knob.
- 401 invalid or missing API key.
- 429 rate limit exceeded (Retry-After header).
- 503 engine_unavailable (Urdu, or English engine/reference missing),
  engine_busy (queue full / timeout, Retry-After header),
  auth_not_configured (no key hash set and dev mode off),
  synthesis_failed (unexpected synthesis error — generic message only).

Synthesis runs off the event loop (M2): ``REGISTRY.synthesize`` is
blocking GPU work, so it is executed via ``asyncio.to_thread`` — a long
generation must not stall ``/health`` or other requests.

Live-call WebSocket streaming, fine-tuning, and hardening are NOT in
this build (Phase 3/4/5) — see README "Not built yet".
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .audio import SAMPLE_RATE, pcm16_to_wav
from .auth import bearer_token, hash_key, require_api_key
from .cache import AudioCache
from .chunking import chunk_text
from .config import SETTINGS
from .engine import REGISTRY, SYNTHESIS_CANCEL, EngineUnavailable, SynthesisCancelled
from .library import Library
from .logging_config import logger
from .metrics import METRICS
from .prosody import (
    TURBO_CFG_EFFECTIVE,
    TURBO_EXAGGERATION_EFFECTIVE,
    ProsodySettings,
    resolve_prosody,
)
from .rate_limit import RATE_LIMITER, SYNTHESIS_QUEUE, URDU_QUEUE, RateLimiter, SynthesisQueue
from .reference_library import ClipStore
from .reference_upload import (
    MAX_UPLOAD_BYTES,
    UploadRejected,
    check_filename,
    check_voice,
    replace_reference,
)
from .telephony_stream import router as telephony_stream_router
from .text_pipeline import prepare_text
from .voices import ENGLISH_VOICE_IDS, VOICES, get_voice


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Optional startup warmup (m7): load the engine so /health reports
    # readiness and the first request does not pay the full load time.
    # Off by default — CPU-only smoke tests start fast.
    # Runs in the BACKGROUND (2026-12-02): on a CPU VM the first start
    # downloads ~1 GB of weights, and a blocking warmup kept /health
    # silent long enough for the container healthcheck to mark the API
    # unhealthy, so the web container never started. /health reports
    # engine_state ("loading" -> "loaded") meanwhile; a request that
    # arrives mid-load waits on the same load (EngineRegistry lock).
    warmup_task: asyncio.Task[None] | None = None
    if SETTINGS.warmup_on_startup:
        warmup_task = asyncio.create_task(asyncio.to_thread(REGISTRY.warmup))
    app.state.warmup_task = warmup_task  # keep a reference (no early GC)
    yield


app = FastAPI(
    title="XploClone API",
    version="0.1.0",
    description="Single-owner voice-cloning TTS — Mubashir Ali's voice only. Phase 1: English MVP.",
    lifespan=lifespan,
)
# Same-origin via the Next.js proxy only (m17). Direct browser calls are
# not supported and no CORS middleware is enabled.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(SETTINGS.allowed_hosts))
app.include_router(telephony_stream_router)  # telephony port Phase 1: WS /v1/tts/stream

# Rate limiter + synthesis queue are shared singletons (api/rate_limit.py)
# so the HTTP endpoint and the telephony WebSocket (api/telephony_stream.py)
# count against the same 60 req/min per key and the same 1-at-a-time
# synthesis slot. Two instances would silently double both limits.
rate_limiter = RATE_LIMITER
# Coarse per-IP limiter, applied BEFORE auth (m5): unauthenticated
# requests must not be able to flood the 401 path for free.
ip_limiter = RateLimiter(per_min=120)
synthesis_queue = SYNTHESIS_QUEUE  # English
urdu_queue = URDU_QUEUE  # Urdu: its own slot (audit P1-7)


def _queue_for(voice_id: str) -> SynthesisQueue:
    return urdu_queue if voice_id == "mubashir-ur" else synthesis_queue


# Identical-request audio cache (in-memory, per process). Keyed by
# (voice_id, normalised text, format, prosody); see api/cache.py.
AUDIO_CACHE = AudioCache(ttl_s=SETTINGS.cache_ttl_s, max_entries=SETTINGS.cache_max_entries)
# Generated-audio library (api/library.py) + which library item each cached
# result came from, so a cache hit can still be rated in the UI.
LIBRARY = Library(Path(SETTINGS.library_dir), SETTINGS.library_max_mb, SETTINGS.library_max_items)
LIBRARY_IDS: OrderedDict[str, str] = OrderedDict()


class TTSRequest(BaseModel):
    voice_id: str = Field(..., description="One of mubashir-en-us, mubashir-en-gb, mubashir-ur")
    # No max_length here: over-long text is a 400 (m1), not Pydantic's 422.
    # The limit is enforced in the endpoint from SETTINGS.max_chars (m6).
    text: str = Field(..., min_length=1)
    format: str = Field("wav", description="wav | pcm16 (mp3 is not supported in v1)")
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
    # Take number (2026-12-02): the engines sample, so each take differs.
    # Part of the cache key — take 2 is a NEW generation, not take 1 again.
    take: int = Field(1, ge=1, le=10)


class RequestLoggingMiddleware:
    """Pure ASGI request logging + ``X-Request-Id``.

    Not ``@app.middleware("http")`` (Starlette's BaseHTTPMiddleware): that one
    re-streams the body and ends it CLEANLY when the app raises mid-stream,
    so a truncated pcm16 stream reached the client as a complete 200
    (audit P1-8). It also hid client disconnects from ``request.receive``.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid.uuid4())[:8]
        started = time.monotonic()

        async def send_with_id(message: Any) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                message["headers"] = [
                    *message["headers"],
                    (b"x-request-id", request_id.encode()),
                ]
                # Never log text content, audio, or API keys — only metadata.
                logger.info(
                    "request",
                    extra={
                        "fields": {
                            "request_id": request_id,
                            "method": scope.get("method", ""),
                            "path": scope.get("path", ""),
                            "status": message["status"],
                            "latency_ms": round((time.monotonic() - started) * 1000.0, 1),
                        }
                    },
                )
            await send(message)

        await self.app(scope, receive, send_with_id)


app.add_middleware(RequestLoggingMiddleware)


@app.get("/health")
def health() -> dict[str, object]:
    # Liveness is always "ok" (m7): this endpoint must answer even while
    # a synthesis is running. Readiness is separate — the engine may
    # legitimately be "not ready" until warmup / the first load.
    ready = (
        REGISTRY.status("mubashir-en-us") == "loaded"
        or REGISTRY.status("mubashir-en-gb") == "loaded"
    )
    return {
        "status": "ok",
        "ready": ready,
        "version": "0.1.0",
        "engines": {
            # The English engine itself (loaded even before any voice clip
            # exists); "ready" above additionally needs a voice clip.
            "en": REGISTRY.load_state,
            # not_configured | loading | loaded | failed | unreachable
            "ur": REGISTRY.urdu.state(),
        },
        "voices": {v.voice_id: REGISTRY.status(v.voice_id) for v in VOICES},
        # What holds the single synthesis slot right now (2026-12-02).
        "synthesis": {"english": synthesis_queue.snapshot(), "urdu": urdu_queue.snapshot()},
        "device": SETTINGS.device,
        "engine": SETTINGS.engine,
        "engine_name": REGISTRY.engine_name,
        # loaded | loading | failed | not_loaded (the installer waits on it)
        "engine_state": REGISTRY.load_state,
        # Pin of the ACTIVE engine (Nano in CPU mode, Turbo on GPU) — it
        # used to show the Turbo pin even when Nano was loaded.
        "chatterbox_revision": REGISTRY.pinned_revision,
        "chatterbox_revision_resolved": REGISTRY.resolved_revision,
    }


@app.get("/metrics", response_class=PlainTextResponse)
def metrics() -> str:
    return METRICS.render_prometheus()


@app.get("/v1/voices")
def list_voices() -> dict[str, object]:
    return {
        "voices": [
            {
                "voice_id": v.voice_id,
                "language": v.language,
                "accent": v.accent,
                # The engine that actually serves this voice right now
                # (chatterbox-nano in CPU mode), not a fixed label.
                "engine": (
                    f"chatterbox-{REGISTRY.engine_name}"
                    if v.voice_id in ENGLISH_VOICE_IDS
                    else ("omnivoice" if REGISTRY.urdu.configured else v.engine)
                ),
                "status": REGISTRY.status(v.voice_id),
                "description": v.description,
            }
            for v in VOICES
        ]
    }


@app.put("/v1/voices/{voice_id}/reference")
async def upload_reference(voice_id: str, request: Request) -> JSONResponse:
    """Replace an English voice's reference clip (owner only — admin key).

    Body: the raw recording (any format ffmpeg reads). Headers:
    ``X-Own-Voice-Confirmed: true`` (required), ``X-Upload-Filename``
    (optional; used only to refuse the AUD-20261023 recordings). See
    api/reference_upload.py for the guards. Never logs the audio.
    """
    started = time.monotonic()
    try:
        check_voice(voice_id, REGISTRY.urdu.configured)
    except UploadRejected as exc:
        return JSONResponse(
            status_code=exc.status, content={"detail": {"code": exc.code, "message": exc.message}}
        )
    require_api_key(request)
    allowed, retry_after = rate_limiter.allow(hash_key(bearer_token(request) or ""))
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={"detail": {"code": "rate_limited", "message": "Rate limit exceeded."}},
            headers={"Retry-After": str(retry_after)},
        )
    try:
        if request.headers.get("x-own-voice-confirmed", "").lower() != "true":
            raise UploadRejected(
                400,
                "consent_required",
                "Confirm that this recording is your own voice (X-Own-Voice-Confirmed: true).",
            )
        check_filename(request.headers.get("x-upload-filename", ""))
        # Read with a hard cap: never buffer more than the limit + 1 byte.
        chunks: list[bytes] = []
        size = 0
        async for part in request.stream():
            size += len(part)
            if size > MAX_UPLOAD_BYTES:
                raise UploadRejected(
                    413, "too_large", f"Recording is over {MAX_UPLOAD_BYTES // (1024 * 1024)} MB."
                )
            chunks.append(part)
        result = await asyncio.to_thread(
            replace_reference,
            REGISTRY.ref_dir,
            voice_id,
            b"".join(chunks),
            unquote(request.headers.get("x-reference-transcript", "")),
            REGISTRY.urdu.configured,
            unquote(request.headers.get("x-upload-filename", "")),
        )
    except UploadRejected as exc:
        METRICS.record(voice_id, str(exc.status), 0.0, error_code=exc.code)
        return JSONResponse(
            status_code=exc.status, content={"detail": {"code": exc.code, "message": exc.message}}
        )
    _reference_changed(voice_id)
    logger.info(
        "reference clip added",
        extra={
            "fields": {
                "voice_id": voice_id,
                "duration_s": result["duration_s"],
                "clips": len(result["clips"]),
                "latency_ms": round((time.monotonic() - started) * 1000.0, 1),
            }
        },
    )
    return JSONResponse(content={**result, "status": REGISTRY.status(voice_id)})


def _reference_changed(voice_id: str) -> None:
    # Audio cached from the OLD reference must never be served for the new
    # one. (The telephony greeting cache keys on the clip's size/mtime.)
    AUDIO_CACHE.clear()
    REGISTRY._ref_stat_cache.pop(voice_id, None)


def _clip_voice_or_error(voice_id: str, request: Request) -> JSONResponse | None:
    """Auth + voice check shared by the clip endpoints (None = OK)."""
    try:
        check_voice(voice_id, REGISTRY.urdu.configured)
    except UploadRejected as exc:
        return JSONResponse(
            status_code=exc.status, content={"detail": {"code": exc.code, "message": exc.message}}
        )
    require_api_key(request)
    return None


@app.get("/v1/voices/{voice_id}/clips")
async def list_clips(voice_id: str, request: Request) -> JSONResponse:
    """The owner's recordings for a voice, their scores, and what is active."""
    if (err := _clip_voice_or_error(voice_id, request)) is not None:
        return err
    data = await asyncio.to_thread(ClipStore(REGISTRY.ref_dir).list, voice_id)
    return JSONResponse(content={**data, "status": REGISTRY.status(voice_id)})


@app.delete("/v1/voices/{voice_id}/clips/{clip_id}")
async def delete_clip(voice_id: str, clip_id: str, request: Request) -> JSONResponse:
    if (err := _clip_voice_or_error(voice_id, request)) is not None:
        return err
    try:
        data = await asyncio.to_thread(ClipStore(REGISTRY.ref_dir).delete, voice_id, clip_id)
    except KeyError:
        return JSONResponse(
            status_code=404, content={"detail": {"code": "no_clip", "message": "No such clip."}}
        )
    _reference_changed(voice_id)
    return JSONResponse(content={**data, "status": REGISTRY.status(voice_id)})


class SelectionRequest(BaseModel):
    mode: str = Field(..., pattern="^(auto|pinned)$")
    clip_id: str | None = Field(None, max_length=32)


@app.post("/v1/voices/{voice_id}/selection")
async def set_selection(voice_id: str, body: SelectionRequest, request: Request) -> JSONResponse:
    """auto = best material across all clips; pinned = always this clip."""
    if (err := _clip_voice_or_error(voice_id, request)) is not None:
        return err
    try:
        data = await asyncio.to_thread(
            ClipStore(REGISTRY.ref_dir).select, voice_id, body.mode, body.clip_id
        )
    except KeyError:
        return JSONResponse(
            status_code=404, content={"detail": {"code": "no_clip", "message": "No such clip."}}
        )
    _reference_changed(voice_id)
    return JSONResponse(content={**data, "status": REGISTRY.status(voice_id)})


@app.get("/v1/voices/{voice_id}/clips/{clip_id}/audio")
async def clip_audio(voice_id: str, clip_id: str, request: Request) -> Response:
    """Listen to an uploaded recording (``active`` = the reference in use)."""
    if (err := _clip_voice_or_error(voice_id, request)) is not None:
        return err
    store = ClipStore(REGISTRY.ref_dir)
    path = (
        store.active_path(voice_id)
        if clip_id == "active"
        else store.clip_audio_path(voice_id, clip_id)
    )
    if path is None or not path.is_file():
        return JSONResponse(
            status_code=404, content={"detail": {"code": "no_clip", "message": "No such clip."}}
        )
    return Response(content=await asyncio.to_thread(path.read_bytes), media_type="audio/wav")


def _no_item() -> JSONResponse:
    return JSONResponse(
        status_code=404, content={"detail": {"code": "no_item", "message": "No such item."}}
    )


@app.get("/v1/library")
async def library_list(
    request: Request, voice_id: str | None = None, limit: int = 50, offset: int = 0
) -> JSONResponse:
    """Generated audio kept on the server, newest first."""
    require_api_key(request)
    limit = max(1, min(200, limit))
    data = await asyncio.to_thread(LIBRARY.list, voice_id, limit, max(0, offset))
    return JSONResponse(content=data)


@app.get("/v1/library/summary")
async def library_summary(request: Request) -> JSONResponse:
    """Likes / dislikes per voice and preset — which style works best."""
    require_api_key(request)
    return JSONResponse(content=await asyncio.to_thread(LIBRARY.summary))


@app.get("/v1/library/{item_id}/audio")
async def library_audio(item_id: str, request: Request) -> Response:
    require_api_key(request)
    path = LIBRARY.audio_path(item_id)
    if path is None:
        return _no_item()
    return Response(content=await asyncio.to_thread(path.read_bytes), media_type="audio/wav")


class RatingRequest(BaseModel):
    rating: int = Field(..., ge=-1, le=1)


@app.patch("/v1/library/{item_id}")
async def library_rate(item_id: str, body: RatingRequest, request: Request) -> JSONResponse:
    """+1 = sounds like me, -1 = does not, 0 = clear."""
    require_api_key(request)
    meta = await asyncio.to_thread(LIBRARY.rate, item_id, body.rating)
    return JSONResponse(content=meta) if meta is not None else _no_item()


@app.delete("/v1/library/{item_id}")
async def library_delete(item_id: str, request: Request) -> JSONResponse:
    require_api_key(request)
    if not await asyncio.to_thread(LIBRARY.delete, item_id):
        return _no_item()
    return JSONResponse(content={"deleted": item_id})


@app.post("/v1/tts")
async def text_to_speech(payload: TTSRequest, request: Request):  # type: ignore[no-untyped-def]
    started = time.monotonic()
    # Per-IP limit before auth (m5).
    client_ip = request.client.host if request.client else "unknown"
    ip_allowed, ip_retry = ip_limiter.allow(f"ip:{client_ip}")
    if not ip_allowed:
        return JSONResponse(
            status_code=429,
            content={
                "detail": {"code": "rate_limited", "message": "Too many requests from this IP."}
            },
            headers={"Retry-After": str(ip_retry)},
        )
    if len(payload.text) > SETTINGS.max_chars:
        METRICS.record(payload.voice_id, "400", 0.0, error_code="text_too_long")
        raise HTTPException(
            status_code=400,
            detail={
                "code": "text_too_long",
                "message": f"Text exceeds {SETTINGS.max_chars} characters.",
            },
        )
    voice = get_voice(payload.voice_id)
    if voice is None:
        METRICS.record(payload.voice_id, "400", 0.0, error_code="unknown_voice")
        raise HTTPException(
            status_code=400,
            detail={
                "code": "unknown_voice",
                "message": f"Unknown voice_id: {payload.voice_id}. "
                "Valid voices: mubashir-en-us, mubashir-en-gb, mubashir-ur.",
            },
        )
    if payload.format not in ("wav", "pcm16"):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "unsupported_format",
                "message": "format must be 'wav' or 'pcm16'. MP3 is not supported in v1.",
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
        )
    except ValueError as exc:
        METRICS.record(payload.voice_id, "400", 0.0, error_code="invalid_preset")
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_preset", "message": str(exc)},
        ) from exc
    require_api_key(request)
    # Rate-limit on the token hash (m5) — not on the full "Bearer …"
    # header, so "Bearer" vs "bearer" spellings share one bucket.
    token = bearer_token(request) or ""
    allowed, retry_after = rate_limiter.allow(hash_key(token))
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
    text = prepare_text(payload.text, voice.language)
    if not text:
        raise HTTPException(
            status_code=400,
            detail={"code": "empty_text", "message": "Text is empty after normalisation."},
        )
    chunks = chunk_text(text)
    # Identical-request cache: the cache stores PCM16; WAV is wrapped
    # from it on a hit. Cache key uses normalised text, so "Hello." and
    # "hello." (same after normalisation) share one entry — AND the
    # prosody fragment, so a "natural" request never gets a cached
    # "default" take.
    take_fragment = f"|take={payload.take}" if payload.take > 1 else ""
    cache_key = AudioCache.key(
        payload.voice_id, text, payload.format, prosody.cache_fragment() + take_fragment
    )
    cached_pcm = AUDIO_CACHE.get(cache_key)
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
        return _audio_response(
            payload, cached_pcm, latency_ms, cache="hit", prosody=prosody,
            library_id=LIBRARY_IDS.get(cache_key),
        )  # fmt: skip
    queue = _queue_for(payload.voice_id)
    acquired = await queue.acquire(f"{payload.voice_id} ({len(payload.text)} chars)")
    if not acquired:
        latency = (time.monotonic() - started) * 1000.0
        METRICS.record(payload.voice_id, "503", latency, error_code="engine_busy")
        return JSONResponse(
            status_code=503,
            content={
                "detail": {
                    "code": "engine_busy",
                    # Says WHAT is running and for how long (2026-12-02).
                    "message": queue.busy_message(),
                }
            },
            headers={"Retry-After": "30"},
        )
    # While we waited, an identical request may have finished (e.g. the
    # owner clicked Generate again after a page reload): serve its result
    # instead of synthesising the same audio a second time.
    late_hit = AUDIO_CACHE.get(cache_key)
    if late_hit is not None:
        queue.release()
        latency_ms = (time.monotonic() - started) * 1000.0
        METRICS.record(payload.voice_id, "200", latency_ms, chars=len(payload.text))
        return _audio_response(
            payload, late_hit, latency_ms, cache="hit", prosody=prosody,
            library_id=LIBRARY_IDS.get(cache_key),
        )  # fmt: skip
    # Per-sentence streaming (pcm16 only): validate the engine BEFORE
    # headers are sent, then stream chunk-by-chunk. WAV stays whole-file
    # because its header needs the total size up front.
    if payload.format == "pcm16" and SETTINGS.stream_per_sentence:
        try:
            await asyncio.to_thread(REGISTRY.ensure_loaded, payload.voice_id)
        except EngineUnavailable as exc:
            queue.release()
            latency = (time.monotonic() - started) * 1000.0
            METRICS.record(payload.voice_id, "503", latency, error_code=exc.code)
            raise HTTPException(
                status_code=503,
                detail={"code": exc.code, "message": exc.reason},
            ) from exc
        # Streaming: the first sentence alone, so the first audio comes early.
        stream_chunks = chunk_text(text, first_sentence_alone=True)
        return _streaming_pcm16_response(payload, stream_chunks, started, cache_key, prosody, queue)
    # Stop between chunks if the client goes away (reload, closed tab): on a
    # CPU a job can run for minutes, and finishing it for nobody held the
    # only synthesis slot (2026-12-02).
    client_gone = threading.Event()

    async def _watch_client() -> None:
        # A blocking receive, not request.is_disconnected(): that one only
        # peeks. The body is already read; the next message is the
        # disconnect when the client leaves.
        while not client_gone.is_set():
            message = await request.receive()
            if message.get("type") == "http.disconnect":
                client_gone.set()
                return
            await asyncio.sleep(0.5)

    watcher = asyncio.create_task(_watch_client())
    cancel_token = SYNTHESIS_CANCEL.set(client_gone)
    try:
        # Blocking GPU work off the event loop (M2).
        result = await asyncio.to_thread(REGISTRY.synthesize, payload.voice_id, chunks, prosody)
    except SynthesisCancelled:
        latency = (time.monotonic() - started) * 1000.0
        METRICS.record(payload.voice_id, "499", latency, error_code="client_disconnected")
        logger.info(
            "synthesis stopped: client gone",
            extra={"fields": {"voice_id": payload.voice_id, "latency_ms": round(latency, 1)}},
        )
        return Response(status_code=499)
    except EngineUnavailable as exc:
        latency = (time.monotonic() - started) * 1000.0
        METRICS.record(payload.voice_id, "503", latency, error_code=exc.code)
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": exc.reason},
        ) from exc
    except Exception as exc:  # noqa: BLE001 — m10: never leak a stack trace
        latency = (time.monotonic() - started) * 1000.0
        METRICS.record(payload.voice_id, "503", latency, error_code="synthesis_failed")
        logger.error(
            "synthesis failed",
            extra={
                "fields": {
                    "voice_id": payload.voice_id,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            },
        )
        raise HTTPException(
            status_code=503,
            detail={"code": "synthesis_failed", "message": "Synthesis failed. Try again shortly."},
        ) from exc
    finally:
        SYNTHESIS_CANCEL.reset(cancel_token)
        watcher.cancel()
        queue.release()

    latency_ms = (time.monotonic() - started) * 1000.0
    METRICS.record(payload.voice_id, "200", latency_ms, chars=len(payload.text))
    logger.info(
        "tts",
        extra={
            "fields": {
                "voice_id": payload.voice_id,
                "chars": len(payload.text),
                "chunks": result.chunks,
                "latency_ms": round(latency_ms, 1),
                "engine_latency_ms": round(result.latency_ms, 1),
                "watermark": result.watermark,
                "preset": prosody.preset,
                "exaggeration": prosody.exaggeration,
                "cfg_weight": prosody.cfg_weight,
                "temperature": prosody.temperature,
            }
        },
    )
    AUDIO_CACHE.put(cache_key, result.pcm16)
    library_id = await asyncio.to_thread(
        _save_to_library, payload, prosody, result.pcm16, latency_ms, cache_key
    )
    return _audio_response(
        payload, result.pcm16, latency_ms, cache="miss", prosody=prosody, library_id=library_id
    )


def _prosody_headers(prosody: ProsodySettings) -> dict[str, str]:
    """Response headers that say what the preset actually did.

    Honest by construction: exaggeration / CFG are "false" on Turbo
    (verified from the chatterbox source — see api/prosody.py), so a client
    can never mistake a preset for a knob the engine honoured.
    """
    return {
        "X-XploClone-Preset": prosody.preset,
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
    is_urdu = payload.voice_id == "mubashir-ur"
    selection = ClipStore(REGISTRY.ref_dir).list(payload.voice_id)["selection"]
    item_id = LIBRARY.save(
        pcm16,
        SAMPLE_RATE,
        {
            "voice_id": payload.voice_id,
            "text": payload.text,
            "preset": prosody.preset,
            "take": payload.take,
            "chars": len(payload.text),
            "latency_ms": round(latency_ms, 1),
            "engine": "omnivoice" if is_urdu else f"chatterbox-{REGISTRY.engine_name}",
            "watermark": REGISTRY.watermark_label(payload.voice_id),
            "reference_clip": (selection.get("active") or {}).get("clip"),
        },
    )
    if item_id:
        LIBRARY_IDS[cache_key] = item_id
        while len(LIBRARY_IDS) > 256:
            LIBRARY_IDS.popitem(last=False)
    return item_id


def _audio_response(
    payload: TTSRequest,
    pcm16: bytes,
    latency_ms: float,
    cache: str,
    prosody: ProsodySettings,
    library_id: str | None = None,
) -> StreamingResponse:
    """Whole-file response (WAV, or pcm16 when streaming is off)."""
    if payload.format == "pcm16":
        body = pcm16
        media_type = "audio/L16; rate=24000"
        extension = "pcm16"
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
            "X-Cache": cache,
            "X-Take": str(payload.take),
            **({"X-Library-Id": library_id} if library_id else {}),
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
        try:
            for chunk in chunks:
                try:
                    pcm = await asyncio.to_thread(
                        REGISTRY.synthesize_one, payload.voice_id, chunk, prosody
                    )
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
                collected.append(pcm)
                yield pcm
            completed = True
        finally:
            queue.release()
            latency_ms = (time.monotonic() - started) * 1000.0
            if completed:
                AUDIO_CACHE.put(cache_key, b"".join(collected))
                await asyncio.to_thread(
                    _save_to_library, payload, prosody, b"".join(collected), latency_ms, cache_key
                )
                METRICS.record(payload.voice_id, "200", latency_ms, chars=len(payload.text))
            elif error_code is not None:
                METRICS.record(payload.voice_id, "503", latency_ms, error_code=error_code)
            else:
                # Generator closed early: the client went away mid-stream.
                METRICS.record(
                    payload.voice_id, "499", latency_ms, error_code="client_disconnected"
                )

    return StreamingResponse(
        _generate(),
        media_type="audio/L16; rate=24000",
        headers={
            "X-XploClone-Voice": payload.voice_id,
            "X-XploClone-Chars": str(len(payload.text)),
            "X-Watermark": REGISTRY.watermark_label(payload.voice_id),
            "X-Cache": "miss",
            "X-Streaming": "per-sentence",
            **_prosody_headers(prosody),
            "Content-Disposition": f'attachment; filename="xploclone-{payload.voice_id}.pcm16"',
        },
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):  # type: ignore[no-untyped-def]
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
