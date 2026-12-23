"""Your voice from a call recording (Step 3b): the call and the other person's
speech are never stored — only candidates the owner must add
(api/call_candidates.py)."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .. import state
from ..access import AccessDenied, caller, require_consent, require_use
from ..common import clip_voice_or_error, denied
from ..engine import (
    REGISTRY,
)
from ..logging_config import logger
from ..reference_upload import (
    UploadRejected,
    check_filename,
)
from ..voices import (
    get_voice,
    is_urdu,
)
from .voices import reference_changed

router = APIRouter()

_CALL_EMBEDDERS: Any = None


def _call_embedders() -> Any:
    """Speaker embeddings from the English engine's own voice encoder
    (Chatterbox, MIT) — no extra model. Loads the English engine if needed."""
    global _CALL_EMBEDDERS
    if _CALL_EMBEDDERS is None:
        from .. import call_extract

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


@router.post("/v1/voices/{voice_id}/call")
async def upload_call(voice_id: str, request: Request) -> JSONResponse:
    """Find the owner's voice in a recorded call; keep it as candidates.

    Body: the call recording (any format ffmpeg reads; mono, or stereo with
    one person per side). Headers (all required): ``X-Own-Voice-Confirmed:
    true`` (one of the voices is yours), ``X-Other-Party-Consent: true`` (the
    other person agreed to the call being processed). ``X-Upload-Filename``
    is checked against the refused recordings."""
    refused = clip_voice_or_error(voice_id, request)
    if refused is not None:
        return refused
    try:
        require_consent(require_use(get_voice(voice_id), caller(request)))
    except AccessDenied as exc:
        return denied(exc)
    from .. import call_candidates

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
        queue = state.synthesis_queue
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
        return denied(exc)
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


@router.get("/v1/voices/{voice_id}/call-candidates")
async def call_candidates_list(voice_id: str, request: Request) -> JSONResponse:
    refused = clip_voice_or_error(voice_id, request)
    if refused is not None:
        return refused
    from .. import call_candidates

    items = await asyncio.to_thread(call_candidates.list_candidates, REGISTRY.ref_dir, voice_id)
    return JSONResponse(content={"candidates": items})


@router.get("/v1/voices/{voice_id}/call-candidates/{cid}/audio")
async def call_candidate_audio(voice_id: str, cid: str, request: Request) -> Response:
    refused = clip_voice_or_error(voice_id, request)
    if refused is not None:
        return refused
    from .. import call_candidates

    path = call_candidates.audio_path(REGISTRY.ref_dir, voice_id, cid)
    if path is None:
        return denied(AccessDenied(404, "no_candidate", "No such candidate."))
    return Response(content=path.read_bytes(), media_type="audio/wav")


class AcceptCandidateRequest(BaseModel):
    transcript: str = Field("", max_length=2000)


@router.post("/v1/voices/{voice_id}/call-candidates/{cid}/accept")
async def call_candidate_accept(
    voice_id: str, cid: str, request: Request, body: AcceptCandidateRequest | None = None
) -> JSONResponse:
    """Add a candidate as a normal recording of this voice (owner's choice).
    Urdu needs ``transcript``: exactly what is said in it."""
    refused = clip_voice_or_error(voice_id, request)
    if refused is not None:
        return refused
    from .. import call_candidates

    transcript = " ".join((body.transcript if body else "").split())
    if is_urdu(voice_id) and not transcript:
        return denied(
            UploadRejected(400, "transcript_required", "Type exactly what is said in it.")
        )
    try:
        result = await asyncio.to_thread(
            call_candidates.accept, REGISTRY.ref_dir, voice_id, cid, transcript
        )
    except KeyError:
        return denied(AccessDenied(404, "no_candidate", "No such candidate."))
    except UploadRejected as exc:
        return denied(exc)
    reference_changed(voice_id)
    logger.info(
        "call candidate added as recording",
        extra={"fields": {"voice_id": voice_id, "clip_added": result["clip"]["id"]}},
    )
    return JSONResponse(content={**result, "status": REGISTRY.status(voice_id)})


@router.delete("/v1/voices/{voice_id}/call-candidates/{cid}")
async def call_candidate_delete(voice_id: str, cid: str, request: Request) -> JSONResponse:
    refused = clip_voice_or_error(voice_id, request)
    if refused is not None:
        return refused
    from .. import call_candidates

    if not await asyncio.to_thread(call_candidates.delete, REGISTRY.ref_dir, voice_id, cid):
        return denied(AccessDenied(404, "no_candidate", "No such candidate."))
    return JSONResponse(content={"deleted": cid})
