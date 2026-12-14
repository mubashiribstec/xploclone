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
- 503 engine_unavailable (Urdu engine not installed/loading or no Urdu
  recording, or English engine/reference missing),
  engine_busy (queue full / timeout, Retry-After header),
  auth_not_configured (no key hash set and dev mode off),
  synthesis_failed (unexpected synthesis error — generic message only).

Synthesis runs off the event loop (M2): ``REGISTRY.synthesize`` is
blocking GPU work, so it is executed via ``asyncio.to_thread`` — a long
generation must not stall ``/health`` or other requests.

The live-call WebSocket (WS /v1/tts/stream, 8 kHz μ-law, English only)
is in ``api/telephony_stream.py``. Barge-in / Gate 3, fine-tuning and
hardening are NOT in this build — see README "Not built yet".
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

from . import engines as engine_choice
from . import logs_read as LOGS
from . import takes as TAKES
from . import users as USERS
from .access import AccessDenied, Caller, caller, can_manage, require_consent, require_use
from .audio import SAMPLE_RATE, pcm16_to_wav
from .auth import bearer_token, hash_key, require_api_key
from .cache import AudioCache
from .chunking import chunk_text
from .config import SETTINGS
from .engine import (
    CHUNK_DONE,
    CURRENT_JOB_ID,
    ENGINE_CHOICE,
    ON_LOADED,
    REGISTRY,
    SYNTHESIS_CANCEL,
    EngineUnavailable,
    SynthesisCancelled,
)
from .jobs import CANCEL_MESSAGES, JOBS, Job, valid_job_id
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
from .voices import (
    VOICES,
    VoiceError,
    all_voices,
    create_voice,
    delete_voice,
    get_voice,
    is_urdu,
    owned_voice_ids,
    update_voice,
)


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
    return urdu_queue if is_urdu(voice_id) else synthesis_queue


# Identical-request audio cache (in-memory, per process). Keyed by
# (voice_id, normalised text, format, prosody); see api/cache.py.
AUDIO_CACHE = AudioCache(ttl_s=SETTINGS.cache_ttl_s, max_entries=SETTINGS.cache_max_entries)
# Generated-audio library (api/library.py) + which library item each cached
# result came from, so a cache hit can still be rated in the UI.
# How often an open request marks its job as watched (api/jobs.py watchdog).
WATCH_TOUCH_S = 5.0
LIBRARY = Library(Path(SETTINGS.library_dir), SETTINGS.library_max_mb, SETTINGS.library_max_items)
LIBRARY_IDS: OrderedDict[str, str] = OrderedDict()


class TTSRequest(BaseModel):
    voice_id: str = Field(..., description="A voice id from GET /v1/voices")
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
    # Portal jobs (2026-12-07): a client-chosen id to poll progress and
    # cancel (GET /v1/jobs/{id}, POST /v1/jobs/{id}/cancel). Optional.
    job_id: str | None = Field(None, max_length=64)
    # Engine for this job (2026-12-07, "install many, use one at a time"):
    # GET /v1/engines lists them. Omitted = the language's default
    # (XPLOCLONE_ENGINE_EN / _UR). Never switched silently.
    engine: str | None = Field(None, max_length=40)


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


# Last generation outcome per language, for honest readiness (2026-12-07).
LANG_RESULTS: dict[str, dict[str, dict[str, object]]] = {"en": {}, "ur": {}}


def _record_language_result(voice_id: str, ok: bool, code: str | None = None) -> None:
    # Readiness is about the language's DEFAULT engine: a job on an optional
    # engine the owner picked (e.g. Qwen refusing for lack of memory) must
    # not mark English as not ready (audit 2026-12-14).
    if ENGINE_CHOICE.get() is not None:
        return
    lang = "ur" if is_urdu(voice_id) else "en"
    entry: dict[str, object] = {"at": time.time()}
    if code:
        entry["code"] = code
    LANG_RESULTS[lang]["last_ok" if ok else "last_error"] = entry


def _last_failed(lang: str) -> dict[str, object] | None:
    err = LANG_RESULTS[lang].get("last_error")
    ok = LANG_RESULTS[lang].get("last_ok")
    if err is None:
        return None
    if ok is not None and float(ok["at"]) > float(err["at"]):  # type: ignore[arg-type]
        return None
    return err


def _readiness() -> dict[str, dict[str, object]]:
    """Per language: can it synthesise right now, and if not, why."""
    en_state = REGISTRY.load_state
    if en_state != "loaded":
        en = {"ready": False, "reason": f"English engine {en_state.replace('_', ' ')}"}
    elif (err := _last_failed("en")) is not None:
        en = {"ready": False, "reason": f"last English generation failed ({err.get('code')})"}
    else:
        en = {"ready": True, "reason": "English engine loaded"}
    if not REGISTRY.urdu.configured:
        ur: dict[str, object] = {"ready": False, "reason": "Urdu engine not installed"}
    else:
        state = REGISTRY.urdu.state()
        if state == "unreachable":
            ur = {"ready": False, "reason": "the API cannot reach the Urdu container"}
        elif state != "loaded":
            ur = {"ready": False, "reason": f"Urdu engine {state.replace('_', ' ')}"}
        elif (err := _last_failed("ur")) is not None:
            ur = {"ready": False, "reason": f"last Urdu generation failed ({err.get('code')})"}
        else:
            ur = {"ready": True, "reason": "Urdu engine loaded"}
    return {"en": en, "ur": ur}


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
        # Liveness is "status" above; readiness PER LANGUAGE (2026-12-07):
        # "ready" alone used to say yes while Urdu was unreachable.
        "readiness": _readiness(),
        "engine_details": {
            "en": {
                "engine": f"chatterbox-{REGISTRY.engine_name}",
                "revision": REGISTRY.resolved_revision or REGISTRY.pinned_revision,
                "loaded_in_s": REGISTRY.load_seconds,
            },
            "ur": {
                k: getattr(REGISTRY.urdu, "last_health", {}).get(k)
                for k in (
                    "workers",
                    "started_at",
                    "loaded_in_s",
                    "num_step",
                    "revision_loaded",
                    "current_job",
                    "rss_gb",
                )
            }
            if REGISTRY.urdu.configured
            else None,
        },
        "speed_s_per_char": JOBS.speed.snapshot(),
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


def _denied(exc: AccessDenied | VoiceError | USERS.UserError | UploadRejected) -> JSONResponse:
    status = getattr(exc, "status", 400)
    return JSONResponse(
        status_code=status, content={"detail": {"code": exc.code, "message": exc.message}}
    )


def _unavailable_reason(v: Any) -> str:
    """Why a voice cannot be used right now (plan 5.2: en-gb said only
    "Unavailable" when it simply had no recording yet)."""
    if not v.has_consent:
        return "needs_consent"
    if is_urdu(v.voice_id):
        if not REGISTRY.urdu.configured:
            return "urdu_not_installed"
        state = REGISTRY.urdu.state()
        if state != "loaded":
            return f"urdu_engine_{state}"
        if not REGISTRY.has_reference(v.voice_id) or not REGISTRY.urdu_transcript(v.voice_id):
            return "no_recording"
        return "unknown"
    if not REGISTRY.has_reference(v.voice_id):
        return "no_recording"
    return f"engine_{REGISTRY.load_state}"


def _voice_json(v: Any, who: Caller | None) -> dict[str, Any]:
    out = v.public()
    # The engine that actually serves this voice right now (chatterbox-nano
    # in CPU mode), not a fixed label.
    out["engine"] = REGISTRY.engine_label(v.voice_id)
    out["status"] = REGISTRY.status(v.voice_id) if v.has_consent else "needs_consent"
    out["reason"] = _unavailable_reason(v) if out["status"] != "loaded" else None
    if who is not None:
        out["mine"] = v.owner == who.username
        out["can_delete"] = can_manage(v, who)
    return out


@app.get("/v1/voices")
def list_voices(request: Request, all: bool = False) -> dict[str, object]:
    """Without the API key: the owner's built-in voices (public, as before).
    With it: the caller's own voices; ``all=1`` (admin) lists everyone's
    voices for management — listing is not using (see api/access.py)."""
    if not request.headers.get("authorization"):
        return {"voices": [_voice_json(v, None) for v in VOICES]}
    require_api_key(request)
    try:
        who = caller(request)
    except AccessDenied as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": exc.message}
        ) from exc
    voices = all_voices()
    if not (all and who.is_admin):
        voices = [v for v in voices if v.owner == who.username]
    return {
        "voices": [_voice_json(v, who) for v in voices],
        "me": {"username": who.username, "role": who.role},
    }


class CreateVoiceRequest(BaseModel):
    person: str = Field(..., min_length=2, max_length=60)
    variant: str = Field(..., pattern="^(en-us|en-gb|ur)$")


@app.post("/v1/voices")
async def create_voice_endpoint(body: CreateVoiceRequest, request: Request) -> JSONResponse:
    """A new voice for the CALLER's own voice. Unusable until its consent
    statement is recorded (Record page)."""
    require_api_key(request)
    try:
        who = caller(request)
        voice = await asyncio.to_thread(create_voice, body.person, body.variant, who.username)
    except (AccessDenied, VoiceError) as exc:
        return _denied(exc)
    logger.info(
        "voice created", extra={"fields": {"voice_id": voice.voice_id, "owner": who.username}}
    )
    return JSONResponse(status_code=201, content=_voice_json(voice, who))


def _remove_voice_files(voice_id: str) -> None:
    import shutil

    ref = Path(REGISTRY.ref_dir)
    for name in (f"{voice_id}.wav", f"{voice_id}.txt"):
        (ref / name).unlink(missing_ok=True)
    folder = ref / voice_id
    if folder.is_dir() and folder.parent == ref:
        shutil.rmtree(folder)
    LIBRARY.delete_voice(voice_id)


@app.delete("/v1/voices/{voice_id}")
async def delete_voice_endpoint(voice_id: str, request: Request) -> JSONResponse:
    """Delete a voice and EVERYTHING recorded or generated with it."""
    require_api_key(request)
    try:
        who = caller(request)
        voice = get_voice(voice_id)
        if voice is None:
            raise AccessDenied(404, "unknown_voice", "Unknown voice.")
        if not can_manage(voice, who):
            raise AccessDenied(403, "not_your_voice", "Only its owner or the admin can delete it.")
        await asyncio.to_thread(delete_voice, voice_id)
    except (AccessDenied, VoiceError) as exc:
        return _denied(exc)
    await asyncio.to_thread(_remove_voice_files, voice_id)
    _reference_changed(voice_id)
    logger.info("voice deleted", extra={"fields": {"voice_id": voice_id, "by": who.username}})
    return JSONResponse(content={"deleted": voice_id})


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
    try:
        voice = require_use(get_voice(voice_id), caller(request))
        require_consent(voice)
    except AccessDenied as exc:
        return _denied(exc)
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
                "clip_added": result["clip"]["id"],
                "active_clip": (result["selection"].get("active") or {}).get("clip"),
                "suggested_clip": (result["selection"].get("suggested") or {}).get("clip"),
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
    try:
        require_use(get_voice(voice_id), caller(request))
    except AccessDenied as exc:
        return _denied(exc)
    return None


# ── Your voice from a call recording (Step 3b, 2026-12-14) ──────────────────
# api/call_candidates.py: the call and the other person's speech are never
# stored; only candidates of the owner's voice, which the owner must add.

_CALL_EMBEDDERS: Any = None


def _call_embedders() -> Any:
    """Speaker embeddings from the English engine's own voice encoder
    (Chatterbox, MIT) — no extra model. Loads the English engine if needed."""
    global _CALL_EMBEDDERS
    if _CALL_EMBEDDERS is None:
        from . import call_extract

        REGISTRY.load_english()
        ve = getattr(REGISTRY._turbo, "ve", None)
        if ve is None:
            raise UploadRejected(
                503,
                "engine_unavailable",
                "The English engine is not loaded; it is needed to recognise your voice.",
            )
        _CALL_EMBEDDERS = call_extract.make_embedder(ve)
    return _CALL_EMBEDDERS


def _rejected(exc: UploadRejected) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status, content={"detail": {"code": exc.code, "message": exc.message}}
    )


@app.post("/v1/voices/{voice_id}/call")
async def upload_call(voice_id: str, request: Request) -> JSONResponse:
    """Find the owner's voice in a recorded call; keep it as candidates.

    Body: the call recording (any format ffmpeg reads; mono, or stereo with
    one person per side). Headers (all required): ``X-Own-Voice-Confirmed:
    true`` (one of the voices is yours), ``X-Other-Party-Consent: true`` (the
    other person agreed to the call being processed). ``X-Upload-Filename``
    is checked against the refused recordings."""
    denied = _clip_voice_or_error(voice_id, request)
    if denied is not None:
        return denied
    try:
        require_consent(require_use(get_voice(voice_id), caller(request)))
    except AccessDenied as exc:
        return _denied(exc)
    from . import call_candidates

    try:
        if request.headers.get("x-own-voice-confirmed", "").lower() != "true":
            raise UploadRejected(
                400, "consent_required", "Confirm that one of the voices in the call is yours."
            )
        if request.headers.get("x-other-party-consent", "").lower() != "true":
            raise UploadRejected(
                400,
                "other_party_consent_required",
                "Only process a call when the other person agreed to it. Their speech "
                "is never kept, but it is analysed to tell your voice apart.",
            )
        filename = unquote(request.headers.get("x-upload-filename", ""))
        check_filename(filename)
        chunks: list[bytes] = []
        size = 0
        async for part in request.stream():
            size += len(part)
            if size > call_candidates.MAX_CALL_BYTES:
                raise UploadRejected(413, "too_large", "The call recording is over 200 MB.")
            chunks.append(part)
        # The English slot (its voice encoder does the work), for every voice.
        queue = synthesis_queue
        if not await queue.acquire("call recording: finding your voice"):
            raise UploadRejected(503, "engine_busy", queue.busy_message())
        try:
            embedders = await asyncio.to_thread(_call_embedders)
            result = await asyncio.to_thread(
                call_candidates.process_call,
                REGISTRY.ref_dir,
                voice_id,
                b"".join(chunks),
                embedders,
                filename,
            )
        finally:
            queue.release()
    except UploadRejected as exc:
        return _rejected(exc)
    logger.info(  # numbers only: never audio, never the file name
        "call processed",
        extra={
            "fields": {
                "voice_id": voice_id,
                "call_s": result["call_s"],
                "channel": result["channel"],
                "yours_s": result["yours_s"],
                "candidates": len(result["candidates"]),
                "seconds": result["seconds"],
            }
        },
    )
    return JSONResponse(content=result)


@app.get("/v1/voices/{voice_id}/call-candidates")
async def call_candidates_list(voice_id: str, request: Request) -> JSONResponse:
    denied = _clip_voice_or_error(voice_id, request)
    if denied is not None:
        return denied
    from . import call_candidates

    items = await asyncio.to_thread(call_candidates.list_candidates, REGISTRY.ref_dir, voice_id)
    return JSONResponse(content={"candidates": items})


@app.get("/v1/voices/{voice_id}/call-candidates/{cid}/audio")
async def call_candidate_audio(voice_id: str, cid: str, request: Request) -> Response:
    denied = _clip_voice_or_error(voice_id, request)
    if denied is not None:
        return denied
    from . import call_candidates

    path = call_candidates.audio_path(REGISTRY.ref_dir, voice_id, cid)
    if path is None:
        return _denied(AccessDenied(404, "no_candidate", "No such candidate."))
    return Response(content=path.read_bytes(), media_type="audio/wav")


class AcceptCandidateRequest(BaseModel):
    transcript: str = Field("", max_length=2000)


@app.post("/v1/voices/{voice_id}/call-candidates/{cid}/accept")
async def call_candidate_accept(
    voice_id: str, cid: str, request: Request, body: AcceptCandidateRequest | None = None
) -> JSONResponse:
    """Add a candidate as a normal recording of this voice (owner's choice).
    Urdu needs ``transcript``: exactly what is said in it."""
    denied = _clip_voice_or_error(voice_id, request)
    if denied is not None:
        return denied
    from . import call_candidates

    transcript = " ".join((body.transcript if body else "").split())
    if is_urdu(voice_id) and not transcript:
        return _rejected(
            UploadRejected(400, "transcript_required", "Type exactly what is said in it.")
        )
    try:
        result = await asyncio.to_thread(
            call_candidates.accept, REGISTRY.ref_dir, voice_id, cid, transcript
        )
    except KeyError:
        return _denied(AccessDenied(404, "no_candidate", "No such candidate."))
    except UploadRejected as exc:
        return _rejected(exc)
    _reference_changed(voice_id)
    logger.info(
        "call candidate added as recording",
        extra={"fields": {"voice_id": voice_id, "clip_added": result["clip"]["id"]}},
    )
    return JSONResponse(content={**result, "status": REGISTRY.status(voice_id)})


@app.delete("/v1/voices/{voice_id}/call-candidates/{cid}")
async def call_candidate_delete(voice_id: str, cid: str, request: Request) -> JSONResponse:
    denied = _clip_voice_or_error(voice_id, request)
    if denied is not None:
        return denied
    from . import call_candidates

    if not await asyncio.to_thread(call_candidates.delete, REGISTRY.ref_dir, voice_id, cid):
        return _denied(AccessDenied(404, "no_candidate", "No such candidate."))
    return JSONResponse(content={"deleted": cid})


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
    # accept = switch to the suggested clean recording (owner approval, ND-P1).
    mode: str = Field(..., pattern="^(auto|pinned|accept)$")
    clip_id: str | None = Field(None, max_length=32)


@app.post("/v1/voices/{voice_id}/selection")
async def set_selection(voice_id: str, body: SelectionRequest, request: Request) -> JSONResponse:
    """auto = keep the active clip, suggest a cleaner one; pinned = always this
    clip; accept = switch to the suggested (or given) clip — the owner's
    explicit approval of a voice change (ND-P1)."""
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
    """Generated audio kept on the server, newest first — the caller's
    own voices only."""
    require_api_key(request)
    try:
        mine = owned_voice_ids(caller(request).username)
    except AccessDenied as exc:
        return _denied(exc)
    limit = max(1, min(200, limit))
    data = await asyncio.to_thread(LIBRARY.list, voice_id, limit, max(0, offset), mine)
    return JSONResponse(content=data)


def _own_item(item_id: str, request: Request) -> bool:
    """True if the library item exists and belongs to the caller's voice."""
    meta = LIBRARY.get(item_id)
    if meta is None:
        return False
    return str(meta.get("voice_id")) in owned_voice_ids(caller(request).username)


@app.get("/v1/library/summary")
async def library_summary(request: Request) -> JSONResponse:
    """Likes / dislikes per voice and preset — which style works best."""
    require_api_key(request)
    try:
        mine = owned_voice_ids(caller(request).username)
    except AccessDenied as exc:
        return _denied(exc)
    return JSONResponse(content=await asyncio.to_thread(LIBRARY.summary, mine))


@app.get("/v1/library/{item_id}/audio")
async def library_audio(item_id: str, request: Request) -> Response:
    require_api_key(request)
    try:
        if not _own_item(item_id, request):
            return _no_item()
    except AccessDenied as exc:
        return _denied(exc)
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
    try:
        if not _own_item(item_id, request):
            return _no_item()
    except AccessDenied as exc:
        return _denied(exc)
    meta = await asyncio.to_thread(LIBRARY.rate, item_id, body.rating)
    return JSONResponse(content=meta) if meta is not None else _no_item()


@app.delete("/v1/library/{item_id}")
async def library_delete(item_id: str, request: Request) -> JSONResponse:
    require_api_key(request)
    try:
        if not _own_item(item_id, request):
            return _no_item()
    except AccessDenied as exc:
        return _denied(exc)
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
                "GET /v1/voices lists the voices you can use.",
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
    try:
        who = caller(request)
        require_use(voice, who)
        require_consent(voice)
    except AccessDenied as exc:
        METRICS.record(payload.voice_id, str(exc.status), 0.0, error_code=exc.code)
        return _denied(exc)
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
    # Engine + its pinned revision are part of the key (2026-12-07): a new
    # engine or new weights never serve audio made by the old ones.
    engine_fragment = f"|engine={engine_id}@{engine_choice.ENGINES[engine_id].revision[:12]}"
    cache_key = AudioCache.key(
        payload.voice_id,
        text,
        payload.format,
        prosody.cache_fragment() + take_fragment + engine_fragment,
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
            [len(c) for c in chunks],
            watched=bool(payload.job_id),
        )
    except ValueError:
        return JSONResponse(
            status_code=409,
            content={"detail": {"code": "job_running", "message": "That job id is running."}},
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
    late_hit = AUDIO_CACHE.get(cache_key)
    if late_hit is not None:
        queue.release()
        latency_ms = (time.monotonic() - started) * 1000.0
        METRICS.record(payload.voice_id, "200", latency_ms, chars=len(payload.text))
        _finish_job(job, late_hit, payload, LIBRARY_IDS.get(cache_key))
        return _audio_response(
            payload, late_hit, latency_ms, cache="hit", prosody=prosody,
            library_id=LIBRARY_IDS.get(cache_key), job_id=job.job_id,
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
        stream_chunks = chunk_text(text, first_sentence_alone=True)
        job.sentence_chars = [len(c) for c in stream_chunks]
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
    return _job_response(job, payload, prosody, started)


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
                        _cancel_job(job, "client_gone")
                    return
                receive = asyncio.ensure_future(request.receive())
    finally:
        receive.cancel()


def _cancel_job(job: Job, reason: str) -> bool:
    """Cancel a job here and, for Urdu, inside the Urdu service too."""
    return JOBS.request_cancel(job, reason)


def _propagate_cancel(job: Job) -> None:
    # Runs for every cancel (endpoint, watchdog, disconnect). The Urdu
    # service stops the generation inside the model (cancel_hooks).
    if is_urdu(job.voice_id) and REGISTRY.urdu.configured:
        threading.Thread(
            target=REGISTRY.urdu.cancel, args=(job.job_id,), name="urdu-cancel", daemon=True
        ).start()
    elif job.engine == engine_choice.QWEN_ID and REGISTRY.qwen.configured:
        threading.Thread(
            target=REGISTRY.qwen.cancel, args=(job.job_id,), name="qwen-cancel", daemon=True
        ).start()


JOBS.on_cancel = _propagate_cancel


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
        JOBS.sentence_done(job, seconds, len(chunk), audio_s)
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
        AUDIO_CACHE.put(cache_key, result.pcm16)
        library_id = await asyncio.to_thread(
            _save_to_library, payload, prosody, result.pcm16, latency_ms, cache_key
        )
        _record_language_result(voice_id, ok=True)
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
        _record_language_result(voice_id, ok=False, code=exc.code)
        JOBS.fail(job, exc.code, exc.reason)
        _log_job_error(job, exc.code, exc.reason)
    except Exception as exc:  # noqa: BLE001 — m10: never leak a stack trace
        latency = (time.monotonic() - started) * 1000.0
        METRICS.record(voice_id, "503", latency, error_code="synthesis_failed")
        logger.error(
            "synthesis failed",
            extra={"fields": {"voice_id": voice_id, "error": f"{type(exc).__name__}: {exc}"}},
        )
        _record_language_result(voice_id, ok=False, code="synthesis_failed")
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
        _record_language_result(voice_id, ok=False, code=reason)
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
    # selection.json only — not a full listing + migration per generation
    # (audit ND-P2-3).
    active_clip = ClipStore(REGISTRY.ref_dir).active_clip_id(payload.voice_id)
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
            "engine": REGISTRY.engine_label(payload.voice_id),
            "watermark": REGISTRY.watermark_label(payload.voice_id),
            "reference_clip": active_clip,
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
    job_id: str | None = None,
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
                    job, time.monotonic() - chunk_started, len(chunk), len(pcm) / 2 / SAMPLE_RATE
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
                AUDIO_CACHE.put(cache_key, b"".join(collected))
                library_id = await asyncio.to_thread(
                    _save_to_library, payload, prosody, b"".join(collected), latency_ms, cache_key
                )
                METRICS.record(payload.voice_id, "200", latency_ms, chars=len(payload.text))
                _record_language_result(payload.voice_id, ok=True)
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
                _record_language_result(payload.voice_id, ok=False, code=error_code)
                JOBS.fail(job, error_code, "Synthesis failed mid-stream.")
                _log_job_error(job, error_code, "synthesis failed mid-stream")
            else:
                # Generator closed early: the client went away mid-stream.
                # Stop the sentence still running in the engine, too.
                _cancel_job(job, "client_gone")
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


# ── Jobs: progress, cancel, result for a reloaded page (2026-12-07) ────────


def _job_for(job_id: str, request: Request) -> Job:
    """The caller's own job (the admin may see and cancel any job)."""
    require_api_key(request)
    who = caller(request)
    job = JOBS.get(job_id) if valid_job_id(job_id) else None
    if job is None or (job.owner != who.username and not who.is_admin):
        raise AccessDenied(404, "no_job", "No such job (or the API restarted since).")
    if job.owner == who.username:
        JOBS.touch(job)
    return job


def _job_json(job: Job) -> dict[str, object]:
    # Inside one sentence, the Urdu service reports its own decoding progress.
    service = None
    if is_urdu(job.voice_id) and REGISTRY.urdu.configured:
        service = REGISTRY.urdu
    elif job.engine == engine_choice.QWEN_ID and REGISTRY.qwen.configured:
        service = REGISTRY.qwen
    if job.stage == "generating" and service is not None:
        remote = service.progress(job.job_id)
        if remote and remote.get("state") == "generating":
            job.inner_fraction = float(remote.get("fraction") or 0.0)  # type: ignore[arg-type]
            job.inner_detail = "decoding (estimate)" if remote.get("estimated") else "decoding"
        elif remote and remote.get("state") == "loading":
            job.inner_detail = "loading the engine"
    out = job.public(JOBS.speed)
    queue = _queue_for(job.voice_id)
    out["slot"] = queue.snapshot()
    out["sentence_timeout_s"] = round(
        JOBS.speed.sentence_timeout_s(
            job.engine, job.sentence_chars[min(job.sentences_done, job.sentences - 1)]
        )
    )
    if job.cancel_reason and job.stage in ("cancelled", "error"):
        out["message"] = CANCEL_MESSAGES.get(job.cancel_reason, job.error or "")
    return out


@app.get("/v1/jobs")
async def jobs_list(request: Request) -> JSONResponse:
    """The caller's running jobs (a reloaded portal page resumes them)."""
    require_api_key(request)
    try:
        who = caller(request)
    except AccessDenied as exc:
        return _denied(exc)
    mine = [j for j in JOBS.list_running() if j.owner == who.username]
    for j in mine:
        JOBS.touch(j)
    return JSONResponse(content={"jobs": [_job_json(j) for j in mine]})


@app.get("/v1/jobs/{job_id}")
async def job_status(job_id: str, request: Request) -> JSONResponse:
    try:
        job = _job_for(job_id, request)
    except AccessDenied as exc:
        return _denied(exc)
    return JSONResponse(content=await asyncio.to_thread(_job_json, job))


@app.post("/v1/jobs/{job_id}/cancel")
@app.post("/v1/tts/{job_id}/cancel")
async def job_cancel(job_id: str, request: Request) -> JSONResponse:
    """Stop this one job: between sentences AND inside the running model call
    (api/cancel_hooks.py; for Urdu inside the Urdu service). Never restarts or
    kills anything; the other language's slot is not touched."""
    try:
        job = _job_for(job_id, request)
    except AccessDenied as exc:
        return _denied(exc)
    by = caller(request).username
    if _cancel_job(job, "user"):
        logger.info("job cancel requested", extra={"fields": {"job_id": job_id, "by": by}})
    return JSONResponse(content=_job_json(job))


@app.get("/v1/jobs/{job_id}/audio")
async def job_audio(job_id: str, request: Request) -> Response:
    """The finished audio of a portal job (for a page that reloaded)."""
    try:
        job = _job_for(job_id, request)
    except AccessDenied as exc:
        return _denied(exc)
    if job.stage != "done" or job.audio is None:
        return JSONResponse(
            status_code=404,
            content={"detail": {"code": "no_audio", "message": "No finished audio for this job."}},
        )
    media = "audio/wav" if job.audio[:4] == b"RIFF" else "audio/L16; rate=24000"
    return Response(
        content=job.audio,
        media_type=media,
        headers={
            "X-Job-Id": job.job_id,
            "X-XploClone-Engine": job.engine,
            **({"X-Library-Id": job.library_id} if job.library_id else {}),
        },
    )


# ── Engines: list (2026-12-07) ─────────────────────────────────────────────


def _engine_state(engine_id: str) -> str:
    if engine_id == engine_choice.QWEN_ID:
        return REGISTRY.qwen.state() if REGISTRY.qwen.configured else "not_installed"
    if engine_id == "omnivoice":
        return REGISTRY.urdu.state() if REGISTRY.urdu.configured else "not_installed"
    if engine_id == engine_choice.chatterbox_id():
        return REGISTRY.load_state
    return "not_installed"


def _engines_json() -> list[dict[str, object]]:
    out = []
    for engine_id, info in engine_choice.ENGINES.items():
        ok, where = engine_choice.installed(
            engine_id, REGISTRY.urdu.configured, REGISTRY.qwen.configured
        )
        item = info.public()
        item.update(
            installed=ok,
            installed_detail=where,
            state=_engine_state(engine_id) if ok else "not_installed",
            default_for=[
                lang for lang in info.languages if engine_choice.default_for(lang) == engine_id
            ],
            measured=engine_choice.MEASURED.get(engine_id, {}),
        )
        out.append(item)
    return out


@app.get("/v1/engines")
async def list_engines(request: Request) -> dict[str, object]:
    """Every engine this build knows, whether it is installed here, its
    state, licence, watermark and measured cost. Choose one per job with
    the ``engine`` field of POST /v1/tts. Never loads an engine."""
    require_api_key(request)
    return {"engines": await asyncio.to_thread(_engines_json)}


@app.post("/v1/engines/qwen/unload")
async def unload_qwen(request: Request) -> JSONResponse:
    """Free the Qwen3-TTS RAM now (admin). The next Qwen job loads it again."""
    try:
        _admin_only(request)
    except AccessDenied as exc:
        return _denied(exc)
    if not REGISTRY.qwen.configured:
        return _denied(AccessDenied(409, "not_installed", "Qwen3-TTS is not installed."))
    ok = await asyncio.to_thread(REGISTRY.qwen.unload)
    logger.info("qwen unload requested", extra={"fields": {"ok": ok}})
    return JSONResponse(status_code=200 if ok else 502, content={"unloaded": ok})


# ── Engines: restart (admin) ───────────────────────────────────────────────


@app.post("/v1/engines/urdu/restart")
async def urdu_restart(request: Request) -> JSONResponse:
    """Restart the Urdu engine: the service exits and Docker starts the same
    container again. No Docker socket, no kill on the host."""
    try:
        who = _admin_only(request)
    except AccessDenied as exc:
        return _denied(exc)
    if not REGISTRY.urdu.configured:
        return _denied(AccessDenied(409, "not_installed", "The Urdu engine is not installed."))
    for job in JOBS.list_running():
        if is_urdu(job.voice_id):
            _cancel_job(job, "user")
    ok = await asyncio.to_thread(REGISTRY.urdu.restart)
    logger.warning("urdu restart requested", extra={"fields": {"by": who.username, "ok": ok}})
    if not ok:
        return _denied(AccessDenied(502, "unreachable", "The Urdu engine did not answer."))
    return JSONResponse(content={"restarting": True})


# ── Logs page (admin) ──────────────────────────────────────────────────────


@app.get("/v1/logs")
async def logs_list(
    request: Request,
    service: str = "api",
    level: str = "",
    job_id: str = "",
    q: str = "",
    limit: int = 200,
    health: bool = False,
) -> JSONResponse:
    try:
        _admin_only(request)
        data = await asyncio.to_thread(
            LOGS.read, service, level, job_id[:64], q[:200], limit, health
        )
    except AccessDenied as exc:
        return _denied(exc)
    except ValueError:
        return _denied(AccessDenied(400, "bad_service", "service: api, urdu, qwen or web."))
    return JSONResponse(content=data)


@app.get("/v1/logs/download")
async def logs_download(request: Request, service: str = "api", day: str = "") -> Response:
    try:
        _admin_only(request)
        name, text = await asyncio.to_thread(LOGS.download_text, service, day[:10])
    except AccessDenied as exc:
        return _denied(exc)
    except (ValueError, FileNotFoundError):
        return _denied(AccessDenied(404, "no_log", "No log file for that service/day."))
    return Response(
        content=text,
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# ── Logins for the people testing with the owner (api/users.py) ────────────


class VerifyRequest(BaseModel):
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=200)


@app.post("/v1/auth/verify")
async def auth_verify(body: VerifyRequest, request: Request) -> JSONResponse:
    """Check a member's password (called by the web login; API key required).
    The admin's password is checked by the web UI itself, never here."""
    require_api_key(request)
    user = await asyncio.to_thread(USERS.verify, body.username, body.password)
    if user is None:
        return JSONResponse(
            status_code=401,
            content={"detail": {"code": "bad_login", "message": "Wrong username or password."}},
        )
    return JSONResponse(content=user)


def _admin_only(request: Request) -> Caller:
    require_api_key(request)
    who = caller(request)
    if not who.is_admin:
        raise AccessDenied(403, "admin_only", "Only the admin can manage logins.")
    return who


class NewUserRequest(BaseModel):
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=200)


class PasswordRequest(BaseModel):
    password: str = Field(..., max_length=200)


@app.get("/v1/users")
async def users_list(request: Request) -> JSONResponse:
    try:
        _admin_only(request)
    except AccessDenied as exc:
        return _denied(exc)
    users = await asyncio.to_thread(USERS.list_users)
    voices = all_voices()
    for u in users:
        u["voices"] = [v.voice_id for v in voices if v.owner == u["username"]]
    return JSONResponse(content={"users": users})


@app.post("/v1/users")
async def users_create(body: NewUserRequest, request: Request) -> JSONResponse:
    try:
        _admin_only(request)
        user = await asyncio.to_thread(USERS.create_user, body.username, body.password)
    except (AccessDenied, USERS.UserError) as exc:
        return _denied(exc)
    logger.info("login created", extra={"fields": {"username": user["username"]}})
    return JSONResponse(status_code=201, content=user)


@app.post("/v1/users/{username}/password")
async def users_password(username: str, body: PasswordRequest, request: Request) -> JSONResponse:
    """Admin resets anyone's password; a member changes their own."""
    require_api_key(request)
    try:
        who = caller(request)
        if not (who.is_admin or who.username == username):
            raise AccessDenied(403, "admin_only", "You can only change your own password.")
        await asyncio.to_thread(USERS.set_password, username, body.password)
    except (AccessDenied, USERS.UserError) as exc:
        return _denied(exc)
    return JSONResponse(content={"ok": True})


@app.delete("/v1/users/{username}")
async def users_delete(username: str, request: Request) -> JSONResponse:
    """Remove a login AND its voices, recordings and generated audio."""
    try:
        _admin_only(request)
        await asyncio.to_thread(USERS.delete_user, username)
    except (AccessDenied, USERS.UserError) as exc:
        return _denied(exc)
    removed = []
    for v in all_voices():
        if v.owner == username and not v.builtin:
            await asyncio.to_thread(delete_voice, v.voice_id)
            await asyncio.to_thread(_remove_voice_files, v.voice_id)
            removed.append(v.voice_id)
    AUDIO_CACHE.clear()
    logger.info("login deleted", extra={"fields": {"username": username, "voices": len(removed)}})
    return JSONResponse(content={"deleted": username, "voices_deleted": removed})


# ── Record page: prompts and takes (api/takes.py) ──────────────────────────


def _usable_voice(voice_id: str, request: Request) -> Any:
    require_api_key(request)
    return require_use(get_voice(voice_id), caller(request))


@app.get("/v1/voices/{voice_id}/prompts")
async def prompts_list(voice_id: str, request: Request) -> JSONResponse:
    """What to read, in order (consent first), with each prompt's take."""
    try:
        voice = _usable_voice(voice_id, request)
    except AccessDenied as exc:
        return _denied(exc)
    index = await asyncio.to_thread(TAKES.load_index, REGISTRY.ref_dir, voice_id)
    prompts = [{**p, "take": index.get(p["id"])} for p in TAKES.prompts_for(voice)]
    summary = await asyncio.to_thread(TAKES.summary, REGISTRY.ref_dir, voice)
    return JSONResponse(
        content={"voice": _voice_json(voice, None), "prompts": prompts, "summary": summary}
    )


@app.put("/v1/voices/{voice_id}/takes/{prompt_id}")
async def take_save(voice_id: str, prompt_id: str, request: Request) -> JSONResponse:
    """Save (or replace) the take for one prompt. Body: the recording.
    ``X-Own-Voice-Confirmed: true`` is required, as for uploads."""
    try:
        voice = _usable_voice(voice_id, request)
        prompt = TAKES.find_prompt(voice, prompt_id)
        if prompt is None:
            raise AccessDenied(404, "unknown_prompt", "Unknown prompt.")
        if not prompt.get("consent"):
            require_consent(voice)
        if request.headers.get("x-own-voice-confirmed", "").lower() != "true":
            raise UploadRejected(400, "consent_required", "Confirm this is your own voice.")
        chunks: list[bytes] = []
        size = 0
        async for part in request.stream():
            size += len(part)
            if size > TAKES.MAX_TAKE_BYTES:
                raise UploadRejected(413, "too_large", "The recording is too large.")
            chunks.append(part)
        meta = await asyncio.to_thread(
            TAKES.save_take, REGISTRY.ref_dir, voice, prompt, b"".join(chunks)
        )
    except (AccessDenied, UploadRejected) as exc:
        return _denied(exc)
    if prompt.get("consent") and not voice.builtin:
        voice = await asyncio.to_thread(
            update_voice,
            voice_id,
            consent={"prompt_id": prompt_id, "recorded_at": meta["recorded_at"]},
        )
        logger.info("voice consent recorded", extra={"fields": {"voice_id": voice_id}})
    summary = await asyncio.to_thread(TAKES.summary, REGISTRY.ref_dir, voice)
    return JSONResponse(
        content={"take": meta, "summary": summary, "status": _voice_json(voice, None)["status"]}
    )


@app.get("/v1/voices/{voice_id}/takes/{prompt_id}/audio")
async def take_audio(voice_id: str, prompt_id: str, request: Request) -> Response:
    try:
        _usable_voice(voice_id, request)
    except AccessDenied as exc:
        return _denied(exc)
    path = TAKES.take_path(REGISTRY.ref_dir, voice_id, prompt_id)
    if path is None:
        return JSONResponse(
            status_code=404, content={"detail": {"code": "no_take", "message": "No take yet."}}
        )
    return Response(content=await asyncio.to_thread(path.read_bytes), media_type="audio/wav")


@app.delete("/v1/voices/{voice_id}/takes/{prompt_id}")
async def take_delete(voice_id: str, prompt_id: str, request: Request) -> JSONResponse:
    try:
        voice = _usable_voice(voice_id, request)
        if prompt_id.endswith("-consent") and not voice.builtin:
            raise AccessDenied(409, "consent_take", "Record the consent statement again instead.")
        await asyncio.to_thread(TAKES.delete_take, REGISTRY.ref_dir, voice_id, prompt_id)
    except AccessDenied as exc:
        return _denied(exc)
    except KeyError:
        return JSONResponse(
            status_code=404, content={"detail": {"code": "no_take", "message": "No take yet."}}
        )
    return JSONResponse(
        content={"summary": await asyncio.to_thread(TAKES.summary, REGISTRY.ref_dir, voice)}
    )


@app.post("/v1/voices/{voice_id}/takes/use-as-reference")
async def takes_to_reference(voice_id: str, request: Request) -> JSONResponse:
    """Join the cleanest sentence takes into one recording for the voice."""
    try:
        voice = _usable_voice(voice_id, request)
        require_consent(voice)
        if voice.variant == "ur" and not REGISTRY.urdu.configured:
            raise UploadRejected(503, "engine_unavailable", "The Urdu engine is not installed.")
        result = await asyncio.to_thread(TAKES.build_reference, REGISTRY.ref_dir, voice)
    except (AccessDenied, UploadRejected) as exc:
        return _denied(exc)
    _reference_changed(voice_id)
    return JSONResponse(content={**result, "status": REGISTRY.status(voice_id)})


@app.get("/v1/voices/{voice_id}/takes/export")
async def takes_export(voice_id: str, request: Request) -> Response:
    """Every take + metadata.csv as a zip: the training set for a fine-tune."""
    try:
        voice = _usable_voice(voice_id, request)
    except AccessDenied as exc:
        return _denied(exc)
    path = await asyncio.to_thread(TAKES.export_zip, REGISTRY.ref_dir, voice)
    try:
        data = await asyncio.to_thread(path.read_bytes)
    finally:
        path.unlink(missing_ok=True)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{voice_id}-recordings.zip"'},
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):  # type: ignore[no-untyped-def]
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
