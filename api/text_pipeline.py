"""Language-aware text preparation, shared by POST /v1/tts and the WebSocket.

English (unchanged): tag policy -> English normalisation -> humanise.
Urdu (2026-12-02): emotion tags are stripped (they are Chatterbox tags the
Urdu engine does not know), then numbers / currency / times are spelled out
in Urdu (api/urdu_text.py). The English normaliser must never touch Urdu
text — it turned digits into English words.
"""

from __future__ import annotations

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
