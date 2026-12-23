"""Language-aware text preparation, shared by POST /v1/tts and the WebSocket.

English (unchanged): tag policy -> English normalisation -> humanise.
Urdu (2026-12-02): emotion tags are stripped (they are Chatterbox tags the
Urdu engine does not know), then numbers / currency / times are spelled out
in Urdu (api/urdu_text.py). The English normaliser must never touch Urdu
text — it turned digits into English words.
"""

from __future__ import annotations

import re

from . import lexicon
from .chunking import chunk_text, with_pause
from .normalize import apply_tag_policy, humanize_text, normalize_text
from .urdu_text import normalize_urdu


def prepare_text(text: str, language: str) -> str:
    if language.lower().startswith("ur"):
        return normalize_urdu(apply_tag_policy(text, allow_tags=False))
    american = language.upper() != "EN-GB"
    # Line by line: normalize_text collapses whitespace, which used to swallow
    # the line breaks humanize_text turns into pauses (audit 2026-12-23).
    lines = (normalize_text(line, american) for line in text.splitlines())
    return humanize_text("\n".join(apply_tag_policy(line, allow_tags=True) for line in lines))


# [pause], [pause 2], [pause 1.5s], [pause 800ms] — file generation only.
_PAUSE_RE = re.compile(r"\[pause(?:\s+(\d+(?:\.\d+)?)\s*(ms|s|sec|seconds?)?)?\]", re.IGNORECASE)
DEFAULT_PAUSE_S, MAX_PAUSE_S = 0.6, 10.0


def _pause_seconds(number: str | None, unit: str | None) -> float:
    if number is None:
        return DEFAULT_PAUSE_S
    seconds = float(number) / (1000.0 if (unit or "").lower() == "ms" else 1.0)
    return min(MAX_PAUSE_S, seconds)


def speech_plan(
    text: str,
    language: str,
    entries: list[lexicon.Entry] | None = None,
    first_sentence_alone: bool = False,
) -> list[str]:
    """What the engine will say, chunk by chunk: pronunciations applied, numbers
    spelled out, ``[pause]`` marks turned into silence after a chunk
    (api/chunking.py ``split_pause``). Empty when there is nothing to say."""
    plan: list[str] = []
    spoken = False
    pos = 0
    marks = [*_PAUSE_RE.finditer(text), None]
    for mark in marks:
        part = text[pos : mark.start() if mark else len(text)]
        prepared = prepare_text(lexicon.apply(part, entries or []), language)
        if prepared:
            chunks = chunk_text(prepared, first_sentence_alone=first_sentence_alone and not spoken)
            plan.extend(chunks)
            spoken = True
        if mark:
            pos = mark.end()
            seconds = _pause_seconds(mark.group(1), mark.group(2))
            if plan:
                plan[-1] = with_pause(plan[-1], seconds)
            else:  # a pause before the first word
                plan.append(with_pause("", seconds))
    return plan if spoken else []
