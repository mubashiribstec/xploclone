"""Library of generated audio (2026-12-02, owner: "generated audio stored").

Before, generated audio lived only in an in-memory cache (1 hour, 32 items)
and in the browser tab. Now every NEW generation from POST /v1/tts is kept
on the server (a Docker volume) with what produced it: text, voice, preset,
take number, engine and the reference recording in use. The owner can list,
play, download, rate (+1 / -1) and delete items. Ratings feed a per-preset
summary so the owner sees which style sounds most like them.

Bounded: XPLOCLONE_LIBRARY_MAX_MB / _MAX_ITEMS. When over, the oldest items
go first — unrated and disliked before liked ones. XPLOCLONE_LIBRARY_MAX_MB=0
turns the library off. The text is stored here by design (it is the owner's
own content, in their private volume); it is still never written to logs.
"""

from __future__ import annotations

import io
import json
import os
import threading
import time
import wave
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_last_id_ns = 0


def _next_id() -> str:
    """Strictly increasing, time-ordered id. A millisecond timestamp + random
    suffix (first version) ordered items saved in the same millisecond
    randomly, so "oldest first" pruning was not guaranteed."""
    global _last_id_ns
    now = max(time.time_ns(), _last_id_ns + 1)
    _last_id_ns = now
    return f"{now:020d}"


def pcm16_wav(pcm16: bytes, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm16)
    return buf.getvalue()


class Library:
    def __init__(self, root: Path, max_mb: int, max_items: int) -> None:
        self.root = Path(root)
        self.max_bytes = max(0, max_mb) * 1024 * 1024
        self.max_items = max_items
        # Parsed metadata by file, valid while the file is unchanged: every
        # save and every list used to re-read and parse up to 1,000 files.
        self._seen: dict[str, tuple[int, dict[str, Any]]] = {}

    @property
    def enabled(self) -> bool:
        return self.max_bytes > 0 and self.max_items > 0

    def _meta_paths(self) -> list[Path]:
        return sorted(self.root.glob("*.json")) if self.root.is_dir() else []

    def _read(self, path: Path) -> dict[str, Any] | None:
        try:
            stamp = path.stat().st_mtime_ns
            known = self._seen.get(path.name)
            if known is None or known[0] != stamp:
                known = (stamp, json.loads(path.read_text(encoding="utf-8")))
                self._seen[path.name] = known
            return dict(known[1])  # a copy: callers edit it (rate)
        except (OSError, ValueError):
            self._seen.pop(path.name, None)
            return None

    def _write_meta(self, meta: dict[str, Any]) -> None:
        path = self.root / f"{meta['id']}.json"
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def save(self, pcm16: bytes, sample_rate: int, meta: dict[str, Any]) -> str | None:
        """Store one generation; returns its id (None when disabled / failed)."""
        if not self.enabled or not pcm16:
            return None
        with _LOCK:
            item_id = _next_id()
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                wav_path = self.root / f"{item_id}.wav"
                tmp = wav_path.with_name(f".{wav_path.name}.tmp")
                tmp.write_bytes(pcm16_wav(pcm16, sample_rate))
                os.replace(tmp, wav_path)
                full = {
                    **meta,
                    "id": item_id,
                    "created_at": time.time(),
                    "duration_s": round(len(pcm16) / 2 / sample_rate, 2),
                    "bytes": wav_path.stat().st_size,
                    "rating": 0,
                }
                self._write_meta(full)
                self._prune()
            except OSError:
                return None  # a full disk must never fail the synthesis itself
        return item_id

    def _prune(self) -> None:
        items = [m for p in self._meta_paths() if (m := self._read(p)) is not None]
        total = sum(int(m.get("bytes", 0)) for m in items)
        # Oldest first; liked items (+1) are removed last.
        order = sorted(items, key=lambda m: (m.get("rating", 0) > 0, m["id"]))
        while order and (total > self.max_bytes or len(order) > self.max_items):
            victim = order.pop(0)
            total -= int(victim.get("bytes", 0))
            for ext in (".wav", ".json"):
                (self.root / f"{victim['id']}{ext}").unlink(missing_ok=True)

    def list(
        self,
        voice_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
        voice_ids: set[str] | None = None,
        query: str = "",
        rating: int | None = None,
    ) -> dict[str, Any]:
        """Newest first. ``query``: words that must all appear in the text.
        ``voice_ids``: only these voices (the caller's own)."""
        with _LOCK:
            items = [m for p in reversed(self._meta_paths()) if (m := self._read(p)) is not None]
        if voice_ids is not None:
            items = [m for m in items if m.get("voice_id") in voice_ids]
        # The caller's own usage (audit ND-P2-4: it used to count every
        # voice's audio, i.e. other people's too).
        used = sum(int(m.get("bytes", 0)) for m in items)
        if voice_id:
            items = [m for m in items if m.get("voice_id") == voice_id]
        if rating is not None:
            items = [m for m in items if m.get("rating", 0) == rating]
        words = query.casefold().split()
        if words:
            items = [m for m in items if all(w in str(m.get("text", "")).casefold() for w in words)]
        return {
            "items": items[offset : offset + limit],
            "total": len(items),
            "bytes_used": used,
            "max_bytes": self.max_bytes,
            "enabled": self.enabled,
        }

    def get(self, item_id: str) -> dict[str, Any] | None:
        if not item_id.isalnum():
            return None
        return self._read(self.root / f"{item_id}.json")

    def audio_path(self, item_id: str) -> Path | None:
        if not item_id.isalnum():
            return None
        path = self.root / f"{item_id}.wav"
        return path if path.is_file() else None

    def rate(self, item_id: str, rating: int) -> dict[str, Any] | None:
        with _LOCK:
            meta = self.get(item_id)
            if meta is None:
                return None
            meta["rating"] = max(-1, min(1, int(rating)))
            self._write_meta(meta)
            return meta

    def delete(self, item_id: str) -> bool:
        with _LOCK:
            if self.get(item_id) is None:
                return False
            for ext in (".wav", ".json"):
                (self.root / f"{item_id}{ext}").unlink(missing_ok=True)
            return True

    def delete_voice(self, voice_id: str) -> int:
        """Remove every generation of a deleted voice."""
        n = 0
        with _LOCK:
            for p in self._meta_paths():
                m = self._read(p)
                if m is not None and m.get("voice_id") == voice_id:
                    for ext in (".wav", ".json"):
                        (self.root / f"{m['id']}{ext}").unlink(missing_ok=True)
                    n += 1
        return n

    def summary(self, voice_ids: set[str] | None = None) -> dict[str, Any]:
        """Ratings per voice + preset: which style the owner likes most."""
        out: dict[str, dict[str, dict[str, int]]] = {}
        with _LOCK:
            metas = [m for p in self._meta_paths() if (m := self._read(p)) is not None]
        for m in metas:
            if voice_ids is not None and m.get("voice_id") not in voice_ids:
                continue
            slot = out.setdefault(str(m.get("voice_id")), {}).setdefault(
                str(m.get("preset", "default")), {"liked": 0, "disliked": 0, "total": 0}
            )
            slot["total"] += 1
            if m.get("rating") == 1:
                slot["liked"] += 1
            elif m.get("rating") == -1:
                slot["disliked"] += 1
        return {"by_voice_and_preset": out}
