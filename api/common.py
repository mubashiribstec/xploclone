"""Helpers shared by the routes: error answers and who-may-do-what checks."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from .access import AccessDenied, Caller, caller, require_use
from .auth import require_api_key
from .engine import REGISTRY
from .lexicon import LexiconError
from .projects import ProjectError
from .reference_upload import UploadRejected, check_voice
from .users import UserError
from .voices import VoiceError, get_voice


def denied(
    exc: AccessDenied | VoiceError | UserError | UploadRejected | ProjectError | LexiconError,
) -> JSONResponse:
    status = getattr(exc, "status", 400)
    return JSONResponse(
        status_code=status, content={"detail": {"code": exc.code, "message": exc.message}}
    )


def admin_only(request: Request) -> Caller:
    require_api_key(request)
    who = caller(request)
    if not who.is_admin:
        raise AccessDenied(403, "admin_only", "Only the admin can manage logins.")
    return who


def usable_voice(voice_id: str, request: Request) -> Any:
    require_api_key(request)
    return require_use(get_voice(voice_id), caller(request))


def clip_voice_or_error(voice_id: str, request: Request) -> JSONResponse | None:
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
        return denied(exc)
    return None
