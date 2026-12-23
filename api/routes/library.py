"""Generated audio kept on the server: list, listen, rate, delete."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .. import state
from ..access import AccessDenied, caller
from ..auth import require_api_key
from ..common import denied
from ..encode import EncodeError, wav_to_mp3
from ..voices import (
    owned_voice_ids,
)

router = APIRouter()


def _no_item() -> JSONResponse:
    return JSONResponse(
        status_code=404, content={"detail": {"code": "no_item", "message": "No such item."}}
    )


@router.get("/v1/library")
async def library_list(
    request: Request,
    voice_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
    q: str = "",
    rating: int | None = None,
) -> JSONResponse:
    """Generated audio kept on the server, newest first — the caller's
    own voices only."""
    require_api_key(request)
    try:
        mine = owned_voice_ids(caller(request).username)
    except AccessDenied as exc:
        return denied(exc)
    limit = max(1, min(200, limit))
    data = await asyncio.to_thread(
        state.LIBRARY.list, voice_id, limit, max(0, offset), mine, q[:200], rating
    )
    return JSONResponse(content=data)


def _own_item(item_id: str, request: Request) -> bool:
    """True if the library item exists and belongs to the caller's voice."""
    meta = state.LIBRARY.get(item_id)
    if meta is None:
        return False
    return str(meta.get("voice_id")) in owned_voice_ids(caller(request).username)


@router.get("/v1/library/summary")
async def library_summary(request: Request) -> JSONResponse:
    """Likes / dislikes per voice and preset — which style works best."""
    require_api_key(request)
    try:
        mine = owned_voice_ids(caller(request).username)
    except AccessDenied as exc:
        return denied(exc)
    return JSONResponse(content=await asyncio.to_thread(state.LIBRARY.summary, mine))


@router.get("/v1/library/{item_id}/audio")
async def library_audio(item_id: str, request: Request, format: str = "wav") -> Response:
    """The WAV, or ``?format=mp3`` (128k; the watermark survives it)."""
    require_api_key(request)
    try:
        if not _own_item(item_id, request):
            return _no_item()
    except AccessDenied as exc:
        return denied(exc)
    path = state.LIBRARY.audio_path(item_id)
    if path is None:
        return _no_item()
    audio = await asyncio.to_thread(path.read_bytes)
    if format == "mp3":
        try:
            mp3 = await asyncio.to_thread(wav_to_mp3, audio)
        except EncodeError as exc:
            return denied(AccessDenied(503, "converter_failed", str(exc)))
        return Response(content=mp3, media_type="audio/mpeg")
    return Response(content=audio, media_type="audio/wav")


class RatingRequest(BaseModel):
    rating: int = Field(..., ge=-1, le=1)


@router.patch("/v1/library/{item_id}")
async def library_rate(item_id: str, body: RatingRequest, request: Request) -> JSONResponse:
    """+1 = sounds like me, -1 = does not, 0 = clear."""
    require_api_key(request)
    try:
        if not _own_item(item_id, request):
            return _no_item()
    except AccessDenied as exc:
        return denied(exc)
    meta = await asyncio.to_thread(state.LIBRARY.rate, item_id, body.rating)
    return JSONResponse(content=meta) if meta is not None else _no_item()


@router.delete("/v1/library/{item_id}")
async def library_delete(item_id: str, request: Request) -> JSONResponse:
    require_api_key(request)
    try:
        if not _own_item(item_id, request):
            return _no_item()
    except AccessDenied as exc:
        return denied(exc)
    if not await asyncio.to_thread(state.LIBRARY.delete, item_id):
        return _no_item()
    return JSONResponse(content={"deleted": item_id})
