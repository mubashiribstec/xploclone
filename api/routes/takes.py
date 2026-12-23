"""The Record page: prompts, takes, "use my takes", training-set export."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .. import takes as TAKES
from ..access import AccessDenied, require_consent
from ..common import denied, usable_voice
from ..engine import (
    REGISTRY,
)
from ..logging_config import logger
from ..reference_upload import (
    UploadRejected,
)
from ..voices import (
    update_voice,
)
from .voices import reference_changed, voice_json

router = APIRouter()


@router.get("/v1/voices/{voice_id}/prompts")
async def prompts_list(voice_id: str, request: Request) -> JSONResponse:
    """What to read, in order (consent first), with each prompt's take."""
    try:
        voice = usable_voice(voice_id, request)
    except AccessDenied as exc:
        return denied(exc)
    index = await asyncio.to_thread(TAKES.load_index, REGISTRY.ref_dir, voice_id)
    prompts = [{**p, "take": index.get(p["id"])} for p in TAKES.prompts_for(voice)]
    summary = await asyncio.to_thread(TAKES.summary, REGISTRY.ref_dir, voice)
    return JSONResponse(
        content={"voice": voice_json(voice, None), "prompts": prompts, "summary": summary}
    )


@router.put("/v1/voices/{voice_id}/takes/{prompt_id}")
async def take_save(voice_id: str, prompt_id: str, request: Request) -> JSONResponse:
    """Save (or replace) the take for one prompt. Body: the recording.
    ``X-Own-Voice-Confirmed: true`` is required, as for uploads."""
    try:
        voice = usable_voice(voice_id, request)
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
        return denied(exc)
    if prompt.get("consent") and not voice.builtin:
        voice = await asyncio.to_thread(
            update_voice,
            voice_id,
            consent={"prompt_id": prompt_id, "recorded_at": meta["recorded_at"]},
        )
        logger.info("voice consent recorded", extra={"fields": {"voice_id": voice_id}})
    summary = await asyncio.to_thread(TAKES.summary, REGISTRY.ref_dir, voice)
    return JSONResponse(
        content={"take": meta, "summary": summary, "status": voice_json(voice, None)["status"]}
    )


@router.get("/v1/voices/{voice_id}/takes/{prompt_id}/audio")
async def take_audio(voice_id: str, prompt_id: str, request: Request) -> Response:
    try:
        usable_voice(voice_id, request)
    except AccessDenied as exc:
        return denied(exc)
    path = TAKES.take_path(REGISTRY.ref_dir, voice_id, prompt_id)
    if path is None:
        return JSONResponse(
            status_code=404, content={"detail": {"code": "no_take", "message": "No take yet."}}
        )
    return Response(content=await asyncio.to_thread(path.read_bytes), media_type="audio/wav")


@router.delete("/v1/voices/{voice_id}/takes/{prompt_id}")
async def take_delete(voice_id: str, prompt_id: str, request: Request) -> JSONResponse:
    try:
        voice = usable_voice(voice_id, request)
        if prompt_id.endswith("-consent") and not voice.builtin:
            raise AccessDenied(409, "consent_take", "Record the consent statement again instead.")
        await asyncio.to_thread(TAKES.delete_take, REGISTRY.ref_dir, voice_id, prompt_id)
    except AccessDenied as exc:
        return denied(exc)
    except KeyError:
        return JSONResponse(
            status_code=404, content={"detail": {"code": "no_take", "message": "No take yet."}}
        )
    return JSONResponse(
        content={"summary": await asyncio.to_thread(TAKES.summary, REGISTRY.ref_dir, voice)}
    )


@router.post("/v1/voices/{voice_id}/takes/use-as-reference")
async def takes_to_reference(voice_id: str, request: Request) -> JSONResponse:
    """Join the cleanest sentence takes into one recording for the voice."""
    try:
        voice = usable_voice(voice_id, request)
        require_consent(voice)
        if voice.variant == "ur" and not REGISTRY.urdu.configured:
            raise UploadRejected(503, "engine_unavailable", "The Urdu engine is not installed.")
        result = await asyncio.to_thread(TAKES.build_reference, REGISTRY.ref_dir, voice)
    except (AccessDenied, UploadRejected) as exc:
        return denied(exc)
    reference_changed(voice_id)
    return JSONResponse(content={**result, "status": REGISTRY.status(voice_id)})


@router.get("/v1/voices/{voice_id}/takes/export")
async def takes_export(voice_id: str, request: Request) -> Response:
    """Every take + metadata.csv as a zip: the training set for a fine-tune."""
    try:
        voice = usable_voice(voice_id, request)
    except AccessDenied as exc:
        return denied(exc)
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
