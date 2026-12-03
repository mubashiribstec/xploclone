"""Who is calling, and may they use this voice? (2026-12-03, multiple voices)

Every API call needs the API key. The web UI (which holds the key
server-side) adds the logged-in person: ``X-XploClone-User`` and
``X-XploClone-Role`` (``admin`` | ``member``). A call without these headers
comes from an integration using the owner's key and acts as the admin.

Rules:
- USE a voice (record, upload, choose clips, generate, export, hear its
  library): only its owner. The admin cannot use a member's voice either —
  that is what stops anyone producing audio in a friend's voice.
- MANAGE (delete a voice, manage logins): the owner of the voice, or admin.
- A voice without its spoken consent recording cannot be used to generate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from fastapi import Request

from .users import exists as member_exists
from .voices import ADMIN, Voice

_NAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{2,31}$")


@dataclass(frozen=True)
class Caller:
    username: str
    role: str  # "admin" | "member"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class AccessDenied(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def caller(request: Request) -> Caller:
    """The person behind this (already API-key-authenticated) request."""
    role = request.headers.get("x-xploclone-role", "").strip().lower()
    name = request.headers.get("x-xploclone-user", "").strip().lower()
    if not role and not name:
        return Caller(ADMIN, "admin")  # integration with the owner's key
    if role == "admin":
        return Caller(ADMIN, "admin")
    if role == "member" and _NAME_RE.match(name) and member_exists(name):
        return Caller(name, "member")
    # A deleted member's session, or a malformed header: no access at all.
    raise AccessDenied(403, "unknown_user", "This login no longer exists. Sign in again.")


def can_use(voice: Voice, who: Caller) -> bool:
    return voice.owner == who.username


def can_manage(voice: Voice, who: Caller) -> bool:
    return voice.owner == who.username or (who.is_admin and not voice.builtin)


def require_use(voice: Voice | None, who: Caller) -> Voice:
    if voice is None:
        raise AccessDenied(400, "unknown_voice", "Unknown voice.")
    if not can_use(voice, who):
        raise AccessDenied(
            403,
            "not_your_voice",
            "Only the person who owns this voice can use it.",
        )
    return voice


def require_consent(voice: Voice) -> None:
    if not voice.has_consent:
        raise AccessDenied(
            403,
            "consent_required",
            "Record the consent statement for this voice first (Record page, first prompt).",
        )
