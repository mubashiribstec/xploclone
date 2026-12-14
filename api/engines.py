"""Engine registry: many engines installed, ONE used per job (2026-12-07).

Owner's rule: "We can install multiple engines but use one at a time."

- Each engine is described here: languages, code + weights licence, pinned
  revision, device, watermark (measured, not assumed), and whether it is
  installed on this server. Describing an engine never loads it.
- Which engine a job uses is explicit, never silent:
  1. the per-job choice (Generate page "Engine", API field ``engine``), else
  2. the per-language default from ``.env`` (``XPLOCLONE_ENGINE_EN``,
     ``XPLOCLONE_ENGINE_UR``).
  An engine that is not installed, or does not speak the voice's language,
  is a 400 with the reason. A job that fails on its engine fails — the API
  never switches to another engine by itself; the portal offers "try
  another engine" as a button.
- One job = one engine from start to finish.

Where engines run: Chatterbox (Nano on CPU / Turbo on GPU) inside the API
process — one variant per process (``XPLOCLONE_ENGINE``); OmniVoice in the
``urdu`` container; Qwen3-TTS in the ``qwen`` container. The Qwen container
loads its model on first use (not at startup), refuses to load without
enough free RAM, and unloads after being idle (``qwen_engine/server.py``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from .config import SETTINGS


@dataclass(frozen=True)
class EngineInfo:
    engine_id: str
    family: str
    languages: tuple[str, ...]  # "en", "ur"
    code_license: str
    weights_license: str
    commercial_use: bool
    revision: str
    device: str
    # What is true about the marking of its output (api/engine.py labels).
    watermark: str
    where: str
    notes: str
    needs_transcript: bool = False

    def public(self) -> dict[str, object]:
        return {
            "engine_id": self.engine_id,
            "family": self.family,
            "languages": list(self.languages),
            "code_license": self.code_license,
            "weights_license": self.weights_license,
            "commercial_use": self.commercial_use,
            "revision": self.revision,
            "device": self.device,
            "watermark": self.watermark,
            "where": self.where,
            "notes": self.notes,
            "needs_transcript": self.needs_transcript,
        }


QWEN_ID = "qwen3-tts-1.7b"

ENGINES: dict[str, EngineInfo] = {
    "chatterbox-nano": EngineInfo(
        "chatterbox-nano",
        "chatterbox",
        ("en",),
        "MIT",
        "MIT",
        True,
        SETTINGS.chatterbox_nano_revision,
        "cpu",
        "perth-preserved",
        "api",
        "Default English engine on CPU (110M). Measured PerTh survival 1.0.",
    ),
    "chatterbox-turbo": EngineInfo(
        "chatterbox-turbo",
        "chatterbox",
        ("en",),
        "MIT",
        "MIT",
        True,
        SETTINGS.chatterbox_revision,
        "gpu",
        "perth-unverified",
        "api",
        "Default English engine on GPU (350M). GPU inference not verified here.",
    ),
    "omnivoice": EngineInfo(
        "omnivoice",
        "omnivoice",
        ("ur",),
        "Apache-2.0",
        "CC-BY-NC-4.0 (+ Higgs Audio 2 tokenizer licence)",
        False,
        "3fc979d1cd72492cd679c5ac2611e0d7ac047ba1",
        "cpu",
        "perth-preserved",
        "urdu container",
        "Urdu. Non-commercial weights: private testing only. Needs the clip's transcript.",
        needs_transcript=True,
    ),
    QWEN_ID: EngineInfo(
        QWEN_ID,
        "qwen3-tts",
        ("en",),
        "Apache-2.0",
        "Apache-2.0",
        True,
        "fd4b254389122332181a7c3db7f27e918eec64e3",
        "cpu",
        "perth-preserved",
        "qwen container",
        "Optional English engine (no Urdu). ~10 GB RAM and several times slower than Nano "
        "on CPU (spike 2026-12-03). Uses the clip's transcript when it has one "
        "(Record page), otherwise the speaker embedding only.",
    ),
}


# What was MEASURED, per engine (docs/BUILD-LOG.md). Shown on the Health
# page's cost cards. Numbers from one host only; never extrapolated.
MEASURED: dict[str, dict[str, object]] = {
    "chatterbox-nano": {
        "host": "sandbox, 2 torch threads, AVX2 on (2026-12-14)",
        "rtf": 2.2,
        "note": "3.7 s of English in 8.1 s (warm); without AVX2 expect slower",
    },
    "chatterbox-turbo": {"host": "", "note": "GPU only; not measured here"},
    "omnivoice": {
        "host": "sandbox, 2 CPUs, AVX2 off, like the owner's VM (2026-12-14)",
        "rtf": 78.3,
        "ram_gb": 5.9,
        "note": "1.9 s of Urdu in 150 s; a 75-character sentence takes ~3 minutes",
    },
    QWEN_ID: {
        "host": "sandbox, 2 CPUs, AVX2 off (2026-12-14)",
        "rtf": 13.1,
        "ram_gb": 9.1,
        "load_s": 31.4,
        "note": "3.0 s of English in 38.7 s; needs ~9 GB RAM while loaded",
    },
}


def chatterbox_id() -> str:
    return "chatterbox-nano" if SETTINGS.engine == "nano" else "chatterbox-turbo"


def default_for(lang: str) -> str:
    """Per-language default (.env), checked against what exists."""
    if lang == "ur":
        return os.environ.get("XPLOCLONE_ENGINE_UR", "omnivoice").strip() or "omnivoice"
    chosen = os.environ.get("XPLOCLONE_ENGINE_EN", "").strip()
    return chosen or chatterbox_id()


class EngineChoiceError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def installed(engine_id: str, urdu: bool, qwen: bool) -> tuple[bool, str]:
    """Whether this server can run the engine at all (not whether it is
    loaded right now). ``urdu`` / ``qwen``: their containers are configured.
    Never loads anything."""
    if engine_id in ("chatterbox-nano", "chatterbox-turbo"):
        if engine_id == chatterbox_id():
            return True, "in the API process"
        other = "GPU" if engine_id == "chatterbox-turbo" else "CPU"
        return False, f"this server runs {chatterbox_id()} (the {other} build is not installed)"
    if engine_id == "omnivoice":
        return (True, "urdu container") if urdu else (False, "install with --urdu")
    if engine_id == QWEN_ID:
        return (True, "qwen container") if qwen else (False, "install with --engines qwen3-tts")
    return False, "unknown engine"


def resolve(lang: str, requested: str | None, urdu: bool, qwen: bool) -> str:
    """The engine a job will use. Explicit choice, else the default; never a
    silent substitute. Raises EngineChoiceError (a 400)."""
    engine_id = (requested or "").strip() or default_for(lang)
    info = ENGINES.get(engine_id)
    if info is None:
        raise EngineChoiceError("unknown_engine", f"Unknown engine: {engine_id}.")
    if lang not in info.languages:
        names = "English" if lang == "en" else "Urdu"
        raise EngineChoiceError(
            "engine_language", f"{engine_id} does not speak {names}; choose another engine."
        )
    ok, why = installed(engine_id, urdu, qwen)
    if not ok:
        raise EngineChoiceError("engine_not_installed", f"{engine_id} is not installed: {why}.")
    return engine_id
