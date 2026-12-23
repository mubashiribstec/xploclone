"""Sentence chunking for streaming TTS (PLAN-v2 §6.2/§6.4).

Long text is split at sentence boundaries so the engine can start speaking
before the whole request is synthesised, and so a single failure does not
lose the whole utterance. Chunks are never silently truncated: if a single
sentence exceeds ``max_chunk_chars`` it is split at clause boundaries
(commas / semicolons), and only as a last resort at a word boundary.
"""

from __future__ import annotations

import re

# "at seven p.m. on Monday" is one sentence: after a.m./p.m. only a capital
# letter starts a new one (2026-12-23).
# Split on . ! ? + space regardless of the next sentence's case (m4):
# "hello world. this is lowercase." is two sentences, not one.
# Urdu (2026-12-02): also split after the Urdu full stop "۔" (U+06D4) and
# question mark "؟" (U+061F), and after ! / ? followed by any letter —
# Urdu script never matched the Latin-only lookahead, so a whole Urdu
# paragraph used to be one "sentence", hard-split at 400 characters.
_SENTENCE_RE = re.compile(
    r"(?<=[.!?])(?<![ap]\.m\.)\s+(?=[A-Za-z\"'“\(])|(?<=[ap]\.m\.)\s+(?=[A-Z\"'“])|(?<=[۔؟])\s+|(?<=[!?])\s+(?=[\u0600-\u06FF])"
)
# Clauses: also the Urdu comma "،" (U+060C) and semicolon "؛" (U+061B).
_CLAUSE_RE = re.compile(r"(?<=[,;:،؛])\s+")

DEFAULT_MAX_CHUNK_CHARS = 400

# A pause the writer asked for travels WITH the chunk before it: the text, this
# mark, then the pause in milliseconds. The engine speaks the text and appends
# that much silence (api/engine.py), so progress counts only spoken parts.
PAUSE_MARK = "\x00"


def with_pause(chunk: str, seconds: float) -> str:
    text, already = split_pause(chunk)
    return f"{text}{PAUSE_MARK}{round((already + seconds) * 1000)}"


def split_pause(chunk: str) -> tuple[str, float]:
    """(spoken text, seconds of silence after it)."""
    text, mark, ms = chunk.partition(PAUSE_MARK)
    return text, int(ms) / 1000.0 if mark else 0.0


def spoken_len(chunk: str) -> int:
    return len(split_pause(chunk)[0])


def split_sentences(text: str) -> list[str]:
    """Split text into sentences. Returns [] for blank input."""
    text = re.sub(r"\s+", " ", text.strip())
    if not text:
        return []
    parts = _SENTENCE_RE.split(text)
    return [p.strip() for p in parts if p.strip()]


def chunk_text(
    text: str,
    max_chunk_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    first_sentence_alone: bool = False,
) -> list[str]:
    """Split text into synthesis chunks of at most ``max_chunk_chars``.

    Short sentences are joined with a space until the limit is reached, so
    the engine keeps natural prosody across short clauses.

    ``first_sentence_alone`` (streaming paths, 2026-12-02): the first
    sentence is its own chunk, so the first audio is ready after ONE
    sentence. Without it, three short sentences were one chunk and the
    first audio came only after all of them (measured TTFA 6.3 s on CPU).
    """
    sentences = split_sentences(text)
    chunks: list[str] = []
    current = ""
    if first_sentence_alone and len(sentences) > 1:
        first = sentences.pop(0)
        if len(first) > max_chunk_chars:
            pieces = _split_long_sentence(first, max_chunk_chars)
            chunks.extend(pieces[:-1])
            first = pieces[-1]
        chunks.append(first)
    for sentence in sentences:
        pieces = [sentence]
        if len(sentence) > max_chunk_chars:
            pieces = _split_long_sentence(sentence, max_chunk_chars)
        for piece in pieces:
            if not current:
                current = piece
            elif len(current) + 1 + len(piece) <= max_chunk_chars:
                current = current + " " + piece
            else:
                chunks.append(current)
                current = piece
    if current:
        chunks.append(current)
    return chunks


def _split_long_sentence(sentence: str, max_chunk_chars: int) -> list[str]:
    clauses = _CLAUSE_RE.split(sentence)
    out: list[str] = []
    current = ""
    for clause in clauses:
        if len(clause) > max_chunk_chars:
            # Last resort: hard split on word boundaries.
            words = clause.split(" ")
            for word in words:
                if not current:
                    current = word
                elif len(current) + 1 + len(word) <= max_chunk_chars:
                    current = current + " " + word
                else:
                    out.append(current)
                    current = word
        elif not current:
            current = clause
        elif len(current) + 1 + len(clause) <= max_chunk_chars:
            current = current + " " + clause
        else:
            out.append(current)
            current = clause
    if current:
        out.append(current)
    return out
