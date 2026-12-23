"""Logins for the people testing with the owner (api/users.py)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import lexicon, state
from .. import users as USERS
from ..access import AccessDenied, caller
from ..auth import require_api_key
from ..common import admin_only, denied
from ..engine import REGISTRY
from ..logging_config import logger
from ..voices import (
    all_voices,
    delete_voice,
)
from .voices import remove_voice_files

router = APIRouter()


class VerifyRequest(BaseModel):
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=200)


@router.post("/v1/auth/verify")
async def auth_verify(body: VerifyRequest, request: Request) -> JSONResponse:
    """Check a member's password (called by the web login; API key required).
    The admin's password is checked by the web UI itself, never here."""
    require_api_key(request)
    user = await asyncio.to_thread(USERS.verify, body.username, body.password)
    if user is None:
        return JSONResponse(
            status_code=401,
            content={"detail": {"code": "bad_login", "message": "Wrong username or password."}},
        )
    return JSONResponse(content=user)


class NewUserRequest(BaseModel):
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=200)


class PasswordRequest(BaseModel):
    password: str = Field(..., max_length=200)


@router.get("/v1/users")
async def users_list(request: Request) -> JSONResponse:
    try:
        admin_only(request)
    except AccessDenied as exc:
        return denied(exc)
    users = await asyncio.to_thread(USERS.list_users)
    voices = all_voices()
    for u in users:
        u["voices"] = [v.voice_id for v in voices if v.owner == u["username"]]
    return JSONResponse(content={"users": users})


@router.post("/v1/users")
async def users_create(body: NewUserRequest, request: Request) -> JSONResponse:
    try:
        admin_only(request)
        user = await asyncio.to_thread(USERS.create_user, body.username, body.password)
    except (AccessDenied, USERS.UserError) as exc:
        return denied(exc)
    logger.info("login created", extra={"fields": {"username": user["username"]}})
    return JSONResponse(status_code=201, content=user)


@router.post("/v1/users/{username}/password")
async def users_password(username: str, body: PasswordRequest, request: Request) -> JSONResponse:
    """Admin resets anyone's password; a member changes their own."""
    require_api_key(request)
    try:
        who = caller(request)
        if not (who.is_admin or who.username == username):
            raise AccessDenied(403, "admin_only", "You can only change your own password.")
        await asyncio.to_thread(USERS.set_password, username, body.password)
    except (AccessDenied, USERS.UserError) as exc:
        return denied(exc)
    return JSONResponse(content={"ok": True})


@router.delete("/v1/users/{username}")
async def users_delete(username: str, request: Request) -> JSONResponse:
    """Remove a login AND its voices, recordings and generated audio."""
    try:
        admin_only(request)
        await asyncio.to_thread(USERS.delete_user, username)
    except (AccessDenied, USERS.UserError) as exc:
        return denied(exc)
    await asyncio.to_thread(lexicon.delete_owner, Path(REGISTRY.ref_dir), username)
    removed = []
    for v in all_voices():
        if v.owner == username and not v.builtin:
            await asyncio.to_thread(delete_voice, v.voice_id)
            await asyncio.to_thread(remove_voice_files, v.voice_id)
            removed.append(v.voice_id)
    state.AUDIO_CACHE.clear()
    logger.info("login deleted", extra={"fields": {"username": username, "voices": len(removed)}})
    return JSONResponse(content={"deleted": username, "voices_deleted": removed})
