"""Studio projects, the pronunciation list, and "what will be read"."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .. import lexicon, state
from ..access import AccessDenied, Caller, caller, require_consent, require_use
from ..audio import pcm16_to_wav
from ..auth import require_api_key
from ..chunking import split_pause
from ..common import denied
from ..config import SETTINGS
from ..encode import EncodeError, pcm16_to_mp3
from ..engine import REGISTRY
from ..projects import ProjectError
from ..text_pipeline import speech_plan
from ..voices import get_voice, is_urdu, owned_voice_ids

router = APIRouter()


def _who(request: Request) -> Caller:
    require_api_key(request)
    return caller(request)


def _own_voice(voice_id: str, who: Caller) -> None:
    require_consent(require_use(get_voice(voice_id), who))


class NewProject(BaseModel):
    title: str = Field("", max_length=200)
    voice_id: str = Field(..., max_length=64)
    text: str = Field("", max_length=200_000)


class Block(BaseModel):
    id: str | None = Field(None, max_length=32)
    text: str = ""


class ProjectChanges(BaseModel):
    title: str | None = Field(None, max_length=200)
    voice_id: str | None = Field(None, max_length=64)
    gap_ms: int | None = Field(None, ge=0, le=5000)
    blocks: list[Block] | None = None


class AttachAudio(BaseModel):
    library_id: str = Field(..., max_length=64)


@router.get("/v1/projects")
async def projects_list(request: Request) -> JSONResponse:
    try:
        who = _who(request)
    except AccessDenied as exc:
        return denied(exc)
    return JSONResponse(
        {"projects": await asyncio.to_thread(state.PROJECTS.overview, who.username)}
    )


@router.post("/v1/projects")
async def project_create(body: NewProject, request: Request) -> JSONResponse:
    try:
        who = _who(request)
        _own_voice(body.voice_id, who)
        project = await asyncio.to_thread(
            state.PROJECTS.create, who.username, body.title, body.voice_id, body.text
        )
    except (AccessDenied, ProjectError) as exc:
        return denied(exc)
    return JSONResponse(state.PROJECTS.public(project), status_code=201)


@router.get("/v1/projects/{pid}")
async def project_get(pid: str, request: Request) -> JSONResponse:
    try:
        project = await asyncio.to_thread(state.PROJECTS.get, pid, _who(request).username)
    except (AccessDenied, ProjectError) as exc:
        return denied(exc)
    return JSONResponse(state.PROJECTS.public(project))


@router.patch("/v1/projects/{pid}")
async def project_update(pid: str, body: ProjectChanges, request: Request) -> JSONResponse:
    """Title, voice, gap and the paragraphs (in order; an ``id`` keeps its audio)."""
    try:
        who = _who(request)
        if body.voice_id:
            _own_voice(body.voice_id, who)
        project = await asyncio.to_thread(
            state.PROJECTS.update, pid, who.username, body.model_dump(exclude_none=True)
        )
    except (AccessDenied, ProjectError) as exc:
        return denied(exc)
    return JSONResponse(state.PROJECTS.public(project))


@router.delete("/v1/projects/{pid}")
async def project_delete(pid: str, request: Request) -> JSONResponse:
    try:
        await asyncio.to_thread(state.PROJECTS.delete, pid, _who(request).username)
    except (AccessDenied, ProjectError) as exc:
        return denied(exc)
    return JSONResponse({"deleted": pid})


@router.post("/v1/projects/{pid}/blocks/{bid}/audio")
async def block_attach(pid: str, bid: str, body: AttachAudio, request: Request) -> JSONResponse:
    """Use a finished generation (Library item) for this paragraph."""
    try:
        who = _who(request)
        item = await asyncio.to_thread(state.LIBRARY.get, body.library_id)
        path = state.LIBRARY.audio_path(body.library_id)
        if (
            item is None
            or path is None
            or item.get("voice_id") not in owned_voice_ids(who.username)
        ):
            raise ProjectError("no_item", "That audio is no longer in the Library.", 404)
        project = await asyncio.to_thread(state.PROJECTS.attach, pid, who.username, bid, item, path)
    except (AccessDenied, ProjectError) as exc:
        return denied(exc)
    return JSONResponse(state.PROJECTS.public(project))


@router.get("/v1/projects/{pid}/blocks/{bid}/audio")
async def block_audio(pid: str, bid: str, request: Request) -> Response:
    try:
        wav = await asyncio.to_thread(state.PROJECTS.block_audio, pid, _who(request).username, bid)
    except (AccessDenied, ProjectError) as exc:
        return denied(exc)
    return Response(wav, media_type="audio/wav")


@router.get("/v1/projects/{pid}/export")
async def project_export(pid: str, request: Request, format: str = "wav") -> Response:
    """The whole script as one file: ``wav``, ``mp3`` or ``srt`` captions. 409
    with the paragraph numbers while any part is missing or out of date."""
    try:
        owner = _who(request).username
        if format == "srt":
            text = await asyncio.to_thread(state.PROJECTS.captions, pid, owner)
            project = await asyncio.to_thread(state.PROJECTS.get, pid, owner)
            body, media = text.encode("utf-8"), "application/x-subrip; charset=utf-8"
        elif format in ("wav", "mp3"):
            project, pcm, rate = await asyncio.to_thread(state.PROJECTS.export, pid, owner)
            encode = pcm16_to_mp3 if format == "mp3" else pcm16_to_wav
            body = await asyncio.to_thread(encode, pcm, rate)
            media = "audio/mpeg" if format == "mp3" else "audio/wav"
        else:
            raise ProjectError("unsupported_format", "format must be wav, mp3 or srt.")
    except EncodeError as exc:
        return denied(ProjectError("converter_failed", str(exc), 503))
    except (AccessDenied, ProjectError) as exc:
        return denied(exc)
    name = re.sub(r"[^A-Za-z0-9]+", "-", project["title"]).strip("-").lower()[:60] or "script"
    return Response(
        body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{name}.{format}"'},
    )


# ── Pronunciation ──────────────────────────────────────────────────────────


class Lists(BaseModel):
    en: list[dict[str, str]] = []
    ur: list[dict[str, str]] = []


@router.get("/v1/pronunciation")
async def pronunciation_get(request: Request) -> JSONResponse:
    try:
        who = _who(request)
    except AccessDenied as exc:
        return denied(exc)
    return JSONResponse(await asyncio.to_thread(lexicon.get, Path(REGISTRY.ref_dir), who.username))


@router.put("/v1/pronunciation")
async def pronunciation_put(body: Lists, request: Request) -> JSONResponse:
    """Replace the caller's list. It applies to their generations only."""
    try:
        who = _who(request)
        saved = await asyncio.to_thread(
            lexicon.put, Path(REGISTRY.ref_dir), who.username, body.model_dump()
        )
    except (AccessDenied, lexicon.LexiconError) as exc:
        return denied(exc)
    return JSONResponse(saved)


class PreviewRequest(BaseModel):
    voice_id: str = Field(..., max_length=64)
    text: str


@router.post("/v1/text/preview")
async def text_preview(body: PreviewRequest, request: Request) -> JSONResponse:
    """The exact words the engine will be given: numbers and abbreviations
    spelled out, pronunciations applied, pauses. Generates nothing."""
    try:
        who = _who(request)
        voice = require_use(get_voice(body.voice_id), who)
    except AccessDenied as exc:
        return denied(exc)
    if len(body.text) > SETTINGS.max_chars:
        limit = SETTINGS.max_chars
        return denied(ProjectError("text_too_long", f"Text exceeds {limit} characters."))
    lists = await asyncio.to_thread(lexicon.get, Path(REGISTRY.ref_dir), who.username)
    entries = lists["ur" if is_urdu(body.voice_id) else "en"]
    parts: list[dict[str, Any]] = []
    for chunk in speech_plan(body.text, voice.language, entries):
        text, pause = split_pause(chunk)
        parts.append({"text": text, "pause_s": pause})
    return JSONResponse({"parts": parts, "chars": sum(len(p["text"]) for p in parts)})
