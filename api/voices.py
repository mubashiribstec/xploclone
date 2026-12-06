"""Voice registry: the owner's built-in voices plus voices people add.

History: v1 served Mubashir Ali's three hardcoded voices only. On 2026-12-03
the owner asked for more voices so the people working with him on XploClone
can test it with THEIR OWN voices. Rules that come with that (enforced in
code, not only in docs):

- Every voice belongs to one login (``owner``). Only that login can upload,
  record, select clips for, or generate with it — including the admin: the
  admin can delete a voice but never speak with someone else's voice
  (``api/access.py``). Direct API-key callers (integrations) act as admin.
- A new voice is unusable until the person records the spoken consent
  statement on the Record page (``consent`` is set when that take is saved).
  The built-in voices are covered by the owner's consent (docs/CONSENT.md).
- No silent fallback: an unknown voice is a 400, an unready one a 503.

Each voice has one language variant: ``en-us`` / ``en-gb`` (Chatterbox) or
``ur`` (the optional OmniVoice engine). Voice ids are ``<slug>-<variant>``
and name the files under the reference folder (``api/reference_library.py``).
Custom voices are stored in ``<ref_dir>/voices.json`` (the private bind mount).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ADMIN = "admin"
MAX_VOICES_PER_OWNER = 6
MAX_VOICES_TOTAL = 40
_LOCK = threading.Lock()

VARIANTS: dict[str, dict[str, str]] = {
    "en-us": {"language": "en-US", "accent": "US", "engine": "chatterbox", "label": "English (US)"},
    "en-gb": {
        "language": "en-GB",
        "accent": "GB",
        "engine": "chatterbox",
        "label": "English (British)",
    },
    "ur": {"language": "ur", "accent": "PK", "engine": "omnivoice", "label": "Urdu (experimental)"},
}
SLUG_RE = re.compile(r"^[a-z][a-z0-9]{1,23}$")
VOICE_ID_RE = re.compile(r"^[a-z][a-z0-9]{1,23}-(en-us|en-gb|ur)$")
RESERVED_SLUGS = {"mubashir", "admin", "api", "test", "new"}


@dataclass(frozen=True)
class Voice:
    voice_id: str
    language: str  # BCP-47-ish code the API accepts; anything else is rejected.
    accent: str
    engine: str
    description: str
    variant: str = ""
    person: str = ""
    owner: str = ADMIN
    builtin: bool = False
    created_at: float = 0.0
    consent: dict[str, Any] | None = field(default=None, compare=False)

    @property
    def label(self) -> str:
        return VARIANTS[self.variant]["label"] if self.variant in VARIANTS else self.voice_id

    @property
    def has_consent(self) -> bool:
        return self.builtin or bool(self.consent)

    def public(self) -> dict[str, Any]:
        return {
            "voice_id": self.voice_id,
            "language": self.language,
            "accent": self.accent,
            "engine": self.engine,
            "description": self.description,
            "variant": self.variant,
            "person": self.person,
            "owner": self.owner,
            "builtin": self.builtin,
            "label": self.label,
            "consent": bool(self.has_consent),
        }


BUILTIN: tuple[Voice, ...] = (
    Voice(
        voice_id="mubashir-en-us",
        language="en-US",
        accent="US",
        engine="chatterbox",
        description="Mubashir Ali, English, US accent.",
        variant="en-us",
        person="Mubashir Ali",
        builtin=True,
    ),
    Voice(
        voice_id="mubashir-en-gb",
        language="en-GB",
        accent="GB",
        engine="chatterbox",
        description="Mubashir Ali, English, British accent.",
        variant="en-gb",
        person="Mubashir Ali",
        builtin=True,
    ),
    Voice(
        voice_id="mubashir-ur",
        language="ur",
        accent="PK",
        engine="omnivoice",
        description="Mubashir Ali, Urdu. Experimental, optional engine (docs/URDU-ENGINE.md).",
        variant="ur",
        person="Mubashir Ali",
        builtin=True,
    ),
)
# Kept for callers that mean "the owner's built-in voices".
VOICES = BUILTIN
URDU_VOICE_ID = "mubashir-ur"


class VoiceError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _ref_dir() -> Path:
    # The same folder the engine reads (tests point it at a temp dir).
    from .engine import REGISTRY  # lazy: engine imports this module

    return Path(REGISTRY.ref_dir)


def _store_path() -> Path:
    return _ref_dir() / "voices.json"


def _load_custom() -> list[Voice]:
    try:
        raw = json.loads(_store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for d in raw.get("voices", []):
        try:
            if not VOICE_ID_RE.match(d["voice_id"]) or d.get("variant") not in VARIANTS:
                continue
            out.append(Voice(**{**d, "builtin": False}))
        except (KeyError, TypeError):
            continue
    return out


def _save_custom(voices: list[Voice]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    data = {"voices": [asdict(v) for v in voices]}
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, path)


def all_voices() -> list[Voice]:
    return [*BUILTIN, *_load_custom()]


def get_voice(voice_id: str) -> Voice | None:
    for voice in BUILTIN:
        if voice.voice_id == voice_id:
            return voice
    if not VOICE_ID_RE.match(voice_id or ""):
        return None
    return next((v for v in _load_custom() if v.voice_id == voice_id), None)


def variant_of(voice_id: str) -> str:
    voice = get_voice(voice_id)
    return voice.variant if voice else ""


def is_urdu(voice_id: str) -> bool:
    return variant_of(voice_id) == "ur"


def is_english(voice_id: str) -> bool:
    return variant_of(voice_id) in ("en-us", "en-gb")


def slugify(person: str) -> str:
    slug = re.sub(r"[^a-z0-9]", "", person.lower())
    if slug and not slug[0].isalpha():
        slug = "v" + slug
    return slug[:24]


def create_voice(person: str, variant: str, owner: str) -> Voice:
    person = re.sub(r"\s+", " ", person).strip()
    if not 2 <= len(person) <= 60:
        raise VoiceError("invalid_name", "Give the person's name (2-60 characters).")
    if variant not in VARIANTS:
        raise VoiceError("invalid_variant", "Language must be en-us, en-gb or ur.")
    slug = slugify(person)
    if not SLUG_RE.match(slug) or slug in RESERVED_SLUGS:
        raise VoiceError("invalid_name", "Use a name with at least two Latin letters.")
    with _LOCK:
        custom = _load_custom()
        if len(custom) >= MAX_VOICES_TOTAL:
            raise VoiceError(
                "too_many_voices", f"This server keeps at most {MAX_VOICES_TOTAL} voices."
            )
        if sum(1 for v in custom if v.owner == owner) >= MAX_VOICES_PER_OWNER:
            raise VoiceError(
                "too_many_voices", f"One login can have at most {MAX_VOICES_PER_OWNER} voices."
            )
        taken = {v.voice_id for v in [*BUILTIN, *custom]}
        base, n = slug, 2
        while f"{slug}-{variant}" in taken:
            slug = f"{base[:22]}{n}"
            n += 1
        meta = VARIANTS[variant]
        voice = Voice(
            voice_id=f"{slug}-{variant}",
            language=meta["language"],
            accent=meta["accent"],
            engine=meta["engine"],
            description=f"{person}, {meta['label']}.",
            variant=variant,
            person=person,
            owner=owner,
            created_at=time.time(),
        )
        _save_custom([*custom, voice])
        return voice


def update_voice(voice_id: str, **changes: Any) -> Voice:
    with _LOCK:
        custom = _load_custom()
        for i, v in enumerate(custom):
            if v.voice_id == voice_id:
                custom[i] = Voice(**{**asdict(v), **changes})
                _save_custom(custom)
                return custom[i]
    raise VoiceError("unknown_voice", "Unknown voice.")


def delete_voice(voice_id: str) -> Voice:
    if any(v.voice_id == voice_id for v in BUILTIN):
        raise VoiceError("builtin_voice", "The built-in voices cannot be deleted.", 403)
    with _LOCK:
        custom = _load_custom()
        voice = next((v for v in custom if v.voice_id == voice_id), None)
        if voice is None:
            raise VoiceError("unknown_voice", "Unknown voice.")
        _save_custom([v for v in custom if v.voice_id != voice_id])
        return voice


def owned_voice_ids(owner: str) -> set[str]:
    return {v.voice_id for v in all_voices() if v.owner == owner}
