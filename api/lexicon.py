"""Pronunciation list: how a name or word should be SAID (2026-12-23).

TTS engines guess the sound of names, brands and abbreviations. Each login
keeps its own list per language ("Xplogent" -> "Explo-gent", "CV" -> "see
vee"). The replacement is applied to whole words, in one pass, before numbers
and abbreviations are spelled out; the text shown and stored in the Library
stays as typed. Stored in ``<ref_dir>/lexicon.json`` (private bind mount).
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

MAX_ENTRIES = 200
MAX_WORD, MAX_SAY = 60, 120
LANGS = ("en", "ur")
_LOCK = threading.Lock()

Entry = dict[str, str]


class LexiconError(ValueError):
    code = "invalid_lexicon"
    status = 400

    @property
    def message(self) -> str:
        return str(self)


def _path(ref_dir: Path) -> Path:
    return Path(ref_dir) / "lexicon.json"


def _load(ref_dir: Path) -> dict[str, dict[str, list[Entry]]]:
    try:
        data: Any = json.loads(_path(ref_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(ref_dir: Path, data: dict[str, dict[str, list[Entry]]]) -> None:
    path = _path(ref_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, path)


def get(ref_dir: Path, owner: str) -> dict[str, list[Entry]]:
    mine = _load(ref_dir).get(owner, {})
    return {lang: list(mine.get(lang, [])) for lang in LANGS}


def _clean(entries: list[Entry]) -> list[Entry]:
    out: list[Entry] = []
    seen: set[str] = set()
    for e in entries:
        word = " ".join(str(e.get("word", "")).split())
        say = " ".join(str(e.get("say", "")).split())
        if not word and not say:
            continue
        if not word or not say:
            raise LexiconError("Each line needs both the word and how to say it.")
        if len(word) > MAX_WORD or len(say) > MAX_SAY:
            raise LexiconError(f"At most {MAX_WORD} characters per word, {MAX_SAY} to say it.")
        if word.casefold() in seen:
            raise LexiconError(f"“{word}” is in the list twice.")
        seen.add(word.casefold())
        out.append({"word": word, "say": say})
    if len(out) > MAX_ENTRIES:
        raise LexiconError(f"At most {MAX_ENTRIES} words per language.")
    return out


def put(ref_dir: Path, owner: str, lists: dict[str, list[Entry]]) -> dict[str, list[Entry]]:
    clean = {lang: _clean(lists.get(lang, [])) for lang in LANGS}
    with _LOCK:
        data = _load(ref_dir)
        data[owner] = clean
        _save(ref_dir, data)
    return clean


def delete_owner(ref_dir: Path, owner: str) -> None:
    with _LOCK:
        data = _load(ref_dir)
        if data.pop(owner, None) is not None:
            _save(ref_dir, data)


def apply(text: str, entries: list[Entry]) -> str:
    """Replace whole words (any case), longest first, in ONE pass — a
    replacement is never replaced again."""
    if not entries:
        return text
    say = {e["word"].casefold(): e["say"] for e in entries}
    words = sorted((re.escape(e["word"]) for e in entries), key=len, reverse=True)
    pattern = re.compile(rf"(?<!\w)(?:{'|'.join(words)})(?!\w)", re.IGNORECASE)
    return pattern.sub(lambda m: say.get(m.group(0).casefold(), m.group(0)), text)
