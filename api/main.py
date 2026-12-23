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
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from .config import SETTINGS
from .engine import REGISTRY
from .logging_config import logger
from .routes import calls, engines, health, jobs, library, logs, studio, takes, tts, users, voices
from .telephony_stream import router as telephony_stream_router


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
for _routes in (health, tts, jobs, voices, calls, takes, library, studio, engines, users, logs):
    app.include_router(_routes.router)
app.include_router(telephony_stream_router)  # telephony port Phase 1: WS /v1/tts/stream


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


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):  # type: ignore[no-untyped-def]
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
