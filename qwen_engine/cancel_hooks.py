"""Stop a model call in the middle, and see how far it got (2026-12-07).

An engine call (one sentence) cannot be interrupted from outside: on the
owner's 2-vCPU host one Urdu sentence runs for many minutes, and the 7 Dec
incident text was a single sentence. So the check happens INSIDE the model:
a forward pre-hook on every transformer layer

- raises ``CancelledInModel`` when the current job's cancel event is set —
  the call unwinds within about one layer (seconds, not minutes), and
- calls an optional ``on_layer`` callback, which the Urdu service uses to
  report real decoding progress (layer calls done / layer calls expected).

The job's event and callback are per THREAD (the thread that runs the model
call), so concurrent requests never see each other's flags. Hooks only read
a flag; with no job attached they do nothing.

The same file is copied to ``urdu_engine/cancel_hooks.py`` (separate image);
``tests/test_cancel_hooks.py`` checks the two copies are identical.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

# Module class names that count as one "layer" (transformer blocks of the
# Chatterbox T3/S3Gen and the Qwen3 backbone in OmniVoice / Qwen3-TTS).
LAYER_SUFFIXES = ("DecoderLayer", "EncoderLayer", "Block", "Layer")

_STATE = threading.local()


class CancelledInModel(Exception):
    """The job was cancelled while the model was running."""


def _hook(_module: Any, _args: Any) -> None:
    event = getattr(_STATE, "event", None)
    if event is not None and event.is_set():
        raise CancelledInModel()
    callback = getattr(_STATE, "on_layer", None)
    if callback is not None:
        callback(_module)


@contextmanager
def watching(
    event: threading.Event | None, on_layer: Callable[[Any], None] | None = None
) -> Iterator[None]:
    """Attach a job's cancel event (and progress callback) to this thread."""
    previous = (getattr(_STATE, "event", None), getattr(_STATE, "on_layer", None))
    _STATE.event, _STATE.on_layer = event, on_layer
    try:
        yield
    finally:
        _STATE.event, _STATE.on_layer = previous


def is_layer(module: Any) -> bool:
    return type(module).__name__.endswith(LAYER_SUFFIXES)


def install(roots: Iterable[Any]) -> int:
    """Hook every layer module under the given root modules (idempotent).
    Returns how many modules are hooked. Roots without ``named_modules`` are
    skipped, so it is safe to pass every attribute of an engine object."""
    hooked = 0
    for root in roots:
        named = getattr(root, "named_modules", None)
        if named is None:
            continue
        for _name, module in named():
            if not is_layer(module):
                continue
            if not getattr(module, "_xploclone_hooked", False):
                module.register_forward_pre_hook(_hook)
                module._xploclone_hooked = True
            hooked += 1
    return hooked


def roots_of(engine_object: Any) -> list[Any]:
    """The torch modules held by an engine object (e.g. ChatterboxTurboTTS
    keeps t3 / s3gen / ve as attributes), or the object itself if it is one."""
    if hasattr(engine_object, "named_modules"):
        return [engine_object]
    attrs = getattr(engine_object, "__dict__", {})
    return [v for v in attrs.values() if hasattr(v, "named_modules")]
