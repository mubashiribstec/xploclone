"""The Logs page (admin): newest lines and one day's file."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .. import logs_read as LOGS
from ..access import AccessDenied
from ..common import admin_only, denied

router = APIRouter()


@router.get("/v1/logs")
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
        admin_only(request)
        data = await asyncio.to_thread(
            LOGS.read, service, level, job_id[:64], q[:200], limit, health
        )
    except AccessDenied as exc:
        return denied(exc)
    except ValueError:
        return denied(AccessDenied(400, "bad_service", "service: api, urdu, qwen or web."))
    return JSONResponse(content=data)


@router.get("/v1/logs/download")
async def logs_download(request: Request, service: str = "api", day: str = "") -> Response:
    try:
        admin_only(request)
        name, text = await asyncio.to_thread(LOGS.download_text, service, day[:10])
    except AccessDenied as exc:
        return denied(exc)
    except (ValueError, FileNotFoundError):
        return denied(AccessDenied(404, "no_log", "No log file for that service/day."))
    return Response(
        content=text,
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
