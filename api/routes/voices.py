"""Voices, their recordings (clips) and which recording is in use."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .. import state
from ..access import AccessDenied, Caller, caller, can_manage, require_consent, require_use
from ..auth import bearer_token, hash_key, require_api_key
from ..common import clip_voice_or_error, denied
from ..engine import (
    REGISTRY,
)
from ..logging_config import logger
from ..metrics import METRICS
from ..reference_library import ClipStore
from ..reference_upload import (
    MAX_UPLOAD_BYTES,
    UploadRejected,
    check_filename,
    check_voice,
    replace_reference,
)
from ..voices import (
    VOICES,
    VoiceError,
    all_voices,
    create_voice,
    delete_voice,
    get_voice,
    is_urdu,
)
from .jobs import cancel_voice_jobs

router = APIRouter()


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


def voice_json(v: Any, who: Caller | None) -> dict[str, Any]:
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


@router.get("/v1/voices")
def list_voices(request: Request, all: bool = False) -> dict[str, object]:
    """Without the API key: the owner's built-in voices (public, as before).
    With it: the caller's own voices; ``all=1`` (admin) lists everyone's
    voices for management — listing is not using (see api/access.py)."""
    if not request.headers.get("authorization"):
        return {"voices": [voice_json(v, None) for v in VOICES]}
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
        "voices": [voice_json(v, who) for v in voices],
        "me": {"username": who.username, "role": who.role},
    }


class CreateVoiceRequest(BaseModel):
    person: str = Field(..., min_length=2, max_length=60)
    variant: str = Field(..., pattern="^(en-us|en-gb|ur)$")


@router.post("/v1/voices")
async def create_voice_endpoint(body: CreateVoiceRequest, request: Request) -> JSONResponse:
    """A new voice for the CALLER's own voice. Unusable until its consent
    statement is recorded (Record page)."""
    require_api_key(request)
    try:
        who = caller(request)
        voice = await asyncio.to_thread(create_voice, body.person, body.variant, who.username)
    except (AccessDenied, VoiceError) as exc:
        return denied(exc)
    logger.info(
        "voice created", extra={"fields": {"voice_id": voice.voice_id, "owner": who.username}}
    )
    return JSONResponse(status_code=201, content=voice_json(voice, who))


def remove_voice_files(voice_id: str) -> None:
    """Everything recorded or generated with a deleted voice. Its running jobs
    are stopped first, so none of them saves audio afterwards."""
    import shutil

    cancel_voice_jobs(voice_id)

    ref = Path(REGISTRY.ref_dir)
    for name in (f"{voice_id}.wav", f"{voice_id}.txt"):
        (ref / name).unlink(missing_ok=True)
    folder = ref / voice_id
    if folder.is_dir() and folder.parent == ref:
        shutil.rmtree(folder)
    state.LIBRARY.delete_voice(voice_id)
    state.PROJECTS.delete_voice(voice_id)


@router.delete("/v1/voices/{voice_id}")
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
        return denied(exc)
    await asyncio.to_thread(remove_voice_files, voice_id)
    reference_changed(voice_id)
    logger.info("voice deleted", extra={"fields": {"voice_id": voice_id, "by": who.username}})
    return JSONResponse(content={"deleted": voice_id})


@router.put("/v1/voices/{voice_id}/reference")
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
        return denied(exc)
    allowed, retry_after = state.rate_limiter.allow(hash_key(bearer_token(request) or ""))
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
    reference_changed(voice_id)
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


def reference_changed(voice_id: str) -> None:
    # Audio cached from the OLD reference must never be served for the new
    # one. (The telephony greeting cache keys on the clip's size/mtime.)
    state.AUDIO_CACHE.clear()
    REGISTRY._ref_stat_cache.pop(voice_id, None)


@router.get("/v1/voices/{voice_id}/clips")
async def list_clips(voice_id: str, request: Request) -> JSONResponse:
    """The owner's recordings for a voice, their scores, and what is active."""
    if (err := clip_voice_or_error(voice_id, request)) is not None:
        return err
    data = await asyncio.to_thread(ClipStore(REGISTRY.ref_dir).list, voice_id)
    return JSONResponse(content={**data, "status": REGISTRY.status(voice_id)})


@router.delete("/v1/voices/{voice_id}/clips/{clip_id}")
async def delete_clip(voice_id: str, clip_id: str, request: Request) -> JSONResponse:
    if (err := clip_voice_or_error(voice_id, request)) is not None:
        return err
    try:
        data = await asyncio.to_thread(ClipStore(REGISTRY.ref_dir).delete, voice_id, clip_id)
    except KeyError:
        return JSONResponse(
            status_code=404, content={"detail": {"code": "no_clip", "message": "No such clip."}}
        )
    reference_changed(voice_id)
    return JSONResponse(content={**data, "status": REGISTRY.status(voice_id)})


class SelectionRequest(BaseModel):
    # accept = switch to the suggested clean recording (owner approval, ND-P1).
    mode: str = Field(..., pattern="^(auto|pinned|accept)$")
    clip_id: str | None = Field(None, max_length=32)


@router.post("/v1/voices/{voice_id}/selection")
async def set_selection(voice_id: str, body: SelectionRequest, request: Request) -> JSONResponse:
    """auto = keep the active clip, suggest a cleaner one; pinned = always this
    clip; accept = switch to the suggested (or given) clip — the owner's
    explicit approval of a voice change (ND-P1)."""
    if (err := clip_voice_or_error(voice_id, request)) is not None:
        return err
    try:
        data = await asyncio.to_thread(
            ClipStore(REGISTRY.ref_dir).select, voice_id, body.mode, body.clip_id
        )
    except KeyError:
        return JSONResponse(
            status_code=404, content={"detail": {"code": "no_clip", "message": "No such clip."}}
        )
    reference_changed(voice_id)
    return JSONResponse(content={**data, "status": REGISTRY.status(voice_id)})


@router.get("/v1/voices/{voice_id}/clips/{clip_id}/audio")
async def clip_audio(voice_id: str, clip_id: str, request: Request) -> Response:
    """Listen to an uploaded recording (``active`` = the reference in use)."""
    if (err := clip_voice_or_error(voice_id, request)) is not None:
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
