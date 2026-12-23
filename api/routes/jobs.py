"""Jobs: progress, cancel, and the result for a page that reloaded."""

from __future__ import annotations

import asyncio
import threading

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .. import engines as engine_choice
from .. import state
from ..access import AccessDenied, caller
from ..auth import require_api_key
from ..common import denied
from ..engine import (
    REGISTRY,
)
from ..jobs import CANCEL_MESSAGES, JOBS, Job, valid_job_id
from ..logging_config import logger
from ..voices import (
    is_urdu,
)

router = APIRouter()


def cancel_job(job: Job, reason: str) -> bool:
    """Cancel a job here and, for Urdu, inside the Urdu service too."""
    return JOBS.request_cancel(job, reason)


def cancel_voice_jobs(voice_id: str) -> int:
    """Stop everything still generating with a voice that is being deleted."""
    running = [j for j in JOBS.list_running() if j.voice_id == voice_id]
    return sum(cancel_job(j, "voice_deleted") for j in running)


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
    queue = state.queue_for(job.voice_id)
    out["slot"] = queue.snapshot()
    out["sentence_timeout_s"] = round(
        JOBS.speed.sentence_timeout_s(
            job.engine, job.sentence_chars[min(job.sentences_done, job.sentences - 1)]
        )
    )
    if job.cancel_reason and job.stage in ("cancelled", "error"):
        out["message"] = CANCEL_MESSAGES.get(job.cancel_reason, job.error or "")
    return out


@router.get("/v1/jobs")
async def jobs_list(request: Request) -> JSONResponse:
    """The caller's running jobs (a reloaded portal page resumes them)."""
    require_api_key(request)
    try:
        who = caller(request)
    except AccessDenied as exc:
        return denied(exc)
    mine = [j for j in JOBS.list_running() if j.owner == who.username]
    for j in mine:
        JOBS.touch(j)
    # In a thread: _job_json asks the Urdu / Qwen service over HTTP (up to 2 s),
    # which froze every other request when it ran on the event loop.
    jobs = await asyncio.to_thread(lambda: [_job_json(j) for j in mine])
    return JSONResponse(content={"jobs": jobs})


@router.get("/v1/jobs/{job_id}")
async def job_status(job_id: str, request: Request) -> JSONResponse:
    try:
        job = _job_for(job_id, request)
    except AccessDenied as exc:
        return denied(exc)
    return JSONResponse(content=await asyncio.to_thread(_job_json, job))


@router.post("/v1/jobs/{job_id}/cancel")
@router.post("/v1/tts/{job_id}/cancel")
async def job_cancel(job_id: str, request: Request) -> JSONResponse:
    """Stop this one job: between sentences AND inside the running model call
    (api/cancel_hooks.py; for Urdu inside the Urdu service). Never restarts or
    kills anything; the other language's slot is not touched."""
    try:
        job = _job_for(job_id, request)
    except AccessDenied as exc:
        return denied(exc)
    by = caller(request).username
    if cancel_job(job, "user"):
        logger.info("job cancel requested", extra={"fields": {"job_id": job_id, "by": by}})
    return JSONResponse(content=await asyncio.to_thread(_job_json, job))


@router.get("/v1/jobs/{job_id}/audio")
async def job_audio(job_id: str, request: Request) -> Response:
    """The finished audio of a portal job (for a page that reloaded)."""
    try:
        job = _job_for(job_id, request)
    except AccessDenied as exc:
        return denied(exc)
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
