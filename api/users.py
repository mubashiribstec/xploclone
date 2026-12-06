"""Member logins for the people testing XploClone with the owner (2026-12-03).

The owner ("admin") keeps the web password set by the installer
(``XPLOCLONE_WEB_PASSWORD_HASH``, checked by the web UI). Members are added
by the admin on the Users page and stored here: username, role and a salted
scrypt hash — never the password. The file lives in the private reference
folder (``<ref_dir>/users.json``, mode 600), next to the voices it governs.

The web UI checks a member's password through ``POST /v1/auth/verify`` (API
key required) and then sends the logged-in name with every call
(``X-XploClone-User``), see ``api/access.py``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

USERNAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{2,31}$")
RESERVED = {"admin", "owner", "root", "api", "system", "mubashir"}
MIN_PASSWORD = 10
MAX_USERS = 25
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}
_LOCK = threading.Lock()


class UserError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _ref_dir() -> Path:
    # The same folder the engine reads (tests point it at a temp dir).
    from .engine import REGISTRY  # lazy: engine imports this module

    return Path(REGISTRY.ref_dir)


def _path() -> Path:
    return _ref_dir() / "users.json"


def _load() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    users = data.get("users", {})
    return users if isinstance(users, dict) else {}


def _save(users: dict[str, dict[str, Any]]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps({"users": users}, indent=1), encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, path)


def _hash(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, **_SCRYPT).hex()  # type: ignore[arg-type]


def _check_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD or len(password) > 200:
        raise UserError("weak_password", f"Use a password of at least {MIN_PASSWORD} characters.")


def list_users() -> list[dict[str, Any]]:
    return [
        {"username": name, "role": u.get("role", "member"), "created_at": u.get("created_at", 0)}
        for name, u in sorted(_load().items())
    ]


def exists(username: str) -> bool:
    return username in _load()


def create_user(username: str, password: str) -> dict[str, Any]:
    username = (username or "").strip().lower()
    if not USERNAME_RE.match(username) or username in RESERVED:
        raise UserError(
            "invalid_username",
            "Username: 3-32 characters, starting with a letter (a-z, 0-9, . _ -).",
        )
    _check_password(password)
    with _LOCK:
        users = _load()
        if username in users:
            raise UserError("user_exists", "That username already exists.", 409)
        if len(users) >= MAX_USERS:
            raise UserError("too_many_users", f"At most {MAX_USERS} logins.", 409)
        salt = secrets.token_bytes(16)
        users[username] = {
            "role": "member",
            "salt": salt.hex(),
            "hash": _hash(password, salt),
            "created_at": time.time(),
        }
        _save(users)
    return {"username": username, "role": "member"}


def set_password(username: str, password: str) -> None:
    _check_password(password)
    with _LOCK:
        users = _load()
        if username not in users:
            raise UserError("unknown_user", "No such user.", 404)
        salt = secrets.token_bytes(16)
        users[username].update(salt=salt.hex(), hash=_hash(password, salt))
        _save(users)


def delete_user(username: str) -> None:
    with _LOCK:
        users = _load()
        if users.pop(username, None) is None:
            raise UserError("unknown_user", "No such user.", 404)
        _save(users)


def verify(username: str, password: str) -> dict[str, Any] | None:
    """The user record if the password matches, else None (constant work)."""
    username = (username or "").strip().lower()
    user = _load().get(username)
    salt = bytes.fromhex(user["salt"]) if user else b"\0" * 16
    got = _hash(password or "", salt)  # hash even for unknown users: no timing hint
    if user and hmac.compare_digest(got, user.get("hash", "")):
        return {"username": username, "role": user.get("role", "member")}
    return None
