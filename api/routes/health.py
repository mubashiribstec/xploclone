"""GET /health and /metrics: liveness, readiness per language, engine details."""

from __future__ import annotations

import time

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from .. import state
from ..config import SETTINGS
from ..engine import (
    ENGINE_CHOICE,
    REGISTRY,
)
from ..jobs import JOBS
from ..metrics import METRICS
from ..voices import (
    VOICES,
    is_urdu,
)

router = APIRouter()

# Last generation outcome per language, for honest readiness (2026-12-07).
LANG_RESULTS: dict[str, dict[str, dict[str, object]]] = {"en": {}, "ur": {}}


def record_language_result(voice_id: str, ok: bool, code: str | None = None) -> None:
    # Readiness is about the language's DEFAULT engine: a job on an optional
    # engine the owner picked (e.g. Qwen refusing for lack of memory) must
    # not mark English as not ready (audit 2026-12-14).
    if ENGINE_CHOICE.get() is not None:
        return
    lang = "ur" if is_urdu(voice_id) else "en"
    entry: dict[str, object] = {"at": time.time()}
    if code:
        entry["code"] = code
    LANG_RESULTS[lang]["last_ok" if ok else "last_error"] = entry


def _last_failed(lang: str) -> dict[str, object] | None:
    err = LANG_RESULTS[lang].get("last_error")
    ok = LANG_RESULTS[lang].get("last_ok")
    if err is None:
        return None
    if ok is not None and float(ok["at"]) > float(err["at"]):  # type: ignore[arg-type]
        return None
    return err


def _readiness() -> dict[str, dict[str, object]]:
    """Per language: can it synthesise right now, and if not, why."""
    en_state = REGISTRY.load_state
    if en_state != "loaded":
        en = {"ready": False, "reason": f"English engine {en_state.replace('_', ' ')}"}
    elif (err := _last_failed("en")) is not None:
        en = {"ready": False, "reason": f"last English generation failed ({err.get('code')})"}
    else:
        en = {"ready": True, "reason": "English engine loaded"}
    if not REGISTRY.urdu.configured:
        ur: dict[str, object] = {"ready": False, "reason": "Urdu engine not installed"}
    else:
        state = REGISTRY.urdu.state()
        if state == "unreachable":
            ur = {"ready": False, "reason": "the API cannot reach the Urdu container"}
        elif state != "loaded":
            ur = {"ready": False, "reason": f"Urdu engine {state.replace('_', ' ')}"}
        elif (err := _last_failed("ur")) is not None:
            ur = {"ready": False, "reason": f"last Urdu generation failed ({err.get('code')})"}
        else:
            ur = {"ready": True, "reason": "Urdu engine loaded"}
    return {"en": en, "ur": ur}


@router.get("/health")
def health() -> dict[str, object]:
    # Liveness is always "ok" (m7): this endpoint must answer even while
    # a synthesis is running. Readiness is separate — the engine may
    # legitimately be "not ready" until warmup / the first load.
    ready = (
        REGISTRY.status("mubashir-en-us") == "loaded"
        or REGISTRY.status("mubashir-en-gb") == "loaded"
    )
    return {
        "status": "ok",
        "ready": ready,
        "version": "0.1.0",
        "engines": {
            # The English engine itself (loaded even before any voice clip
            # exists); "ready" above additionally needs a voice clip.
            "en": REGISTRY.load_state,
            # not_configured | loading | loaded | failed | unreachable
            "ur": REGISTRY.urdu.state(),
        },
        "voices": {v.voice_id: REGISTRY.status(v.voice_id) for v in VOICES},
        # Liveness is "status" above; readiness PER LANGUAGE (2026-12-07):
        # "ready" alone used to say yes while Urdu was unreachable.
        "readiness": _readiness(),
        "engine_details": {
            "en": {
                "engine": f"chatterbox-{REGISTRY.engine_name}",
                "revision": REGISTRY.resolved_revision or REGISTRY.pinned_revision,
                "loaded_in_s": REGISTRY.load_seconds,
            },
            "ur": {
                k: getattr(REGISTRY.urdu, "last_health", {}).get(k)
                for k in (
                    "workers",
                    "started_at",
                    "loaded_in_s",
                    "num_step",
                    "revision_loaded",
                    "current_job",
                    "rss_gb",
                )
            }
            if REGISTRY.urdu.configured
            else None,
        },
        "speed_s_per_char": JOBS.speed.snapshot(),
        # What holds the single synthesis slot right now (2026-12-02).
        "synthesis": {
            "english": state.synthesis_queue.snapshot(),
            "urdu": state.urdu_queue.snapshot(),
        },
        "device": SETTINGS.device,
        "engine": SETTINGS.engine,
        "engine_name": REGISTRY.engine_name,
        # loaded | loading | failed | not_loaded (the installer waits on it)
        "engine_state": REGISTRY.load_state,
        # Pin of the ACTIVE engine (Nano in CPU mode, Turbo on GPU) — it
        # used to show the Turbo pin even when Nano was loaded.
        "chatterbox_revision": REGISTRY.pinned_revision,
        "chatterbox_revision_resolved": REGISTRY.resolved_revision,
    }


@router.get("/metrics", response_class=PlainTextResponse)
def metrics() -> str:
    return METRICS.render_prometheus()
