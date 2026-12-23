"""Engines: list, free the Qwen memory, restart the Urdu engine."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .. import engines as engine_choice
from ..access import AccessDenied
from ..auth import require_api_key
from ..common import admin_only, denied
from ..engine import (
    REGISTRY,
)
from ..jobs import JOBS
from ..logging_config import logger
from ..voices import (
    is_urdu,
)
from .jobs import cancel_job

router = APIRouter()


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


@router.get("/v1/engines")
async def list_engines(request: Request) -> dict[str, object]:
    """Every engine this build knows, whether it is installed here, its
    state, licence, watermark and measured cost. Choose one per job with
    the ``engine`` field of POST /v1/tts. Never loads an engine."""
    require_api_key(request)
    return {"engines": await asyncio.to_thread(_engines_json)}


@router.post("/v1/engines/qwen/unload")
async def unload_qwen(request: Request) -> JSONResponse:
    """Free the Qwen3-TTS RAM now (admin). The next Qwen job loads it again."""
    try:
        admin_only(request)
    except AccessDenied as exc:
        return denied(exc)
    if not REGISTRY.qwen.configured:
        return denied(AccessDenied(409, "not_installed", "Qwen3-TTS is not installed."))
    ok = await asyncio.to_thread(REGISTRY.qwen.unload)
    logger.info("qwen unload requested", extra={"fields": {"ok": ok}})
    return JSONResponse(status_code=200 if ok else 502, content={"unloaded": ok})


@router.post("/v1/engines/urdu/restart")
async def urdu_restart(request: Request) -> JSONResponse:
    """Restart the Urdu engine: the service exits and Docker starts the same
    container again. No Docker socket, no kill on the host."""
    try:
        who = admin_only(request)
    except AccessDenied as exc:
        return denied(exc)
    if not REGISTRY.urdu.configured:
        return denied(AccessDenied(409, "not_installed", "The Urdu engine is not installed."))
    for job in JOBS.list_running():
        if is_urdu(job.voice_id):
            cancel_job(job, "user")
    ok = await asyncio.to_thread(REGISTRY.urdu.restart)
    logger.warning("urdu restart requested", extra={"fields": {"by": who.username, "ok": ok}})
    if not ok:
        return denied(AccessDenied(502, "unreachable", "The Urdu engine did not answer."))
    return JSONResponse(content={"restarting": True})
