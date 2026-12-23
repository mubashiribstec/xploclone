"""Studio: long scripts made paragraph by paragraph (2026-12-23).

One long generation is all-or-nothing: a single bad sentence means doing it all
again (hours for Urdu on a CPU). A project keeps a script as paragraphs, each
with its own audio, so one can be re-done alone; the finished parts are joined
into one WAV / MP3, with captions (SRT).

- Audio is COPIED from the Library when it is attached: Library pruning or a
  delete there never breaks a project.
- Editing a paragraph marks its audio ``stale``; the export refuses (with the
  list of paragraphs) while any part is missing or stale — never a file with a
  silent hole.
- A project belongs to one login and one voice; deleting the voice deletes it.

Layout: ``<library_dir>/projects/<id>/project.json`` + ``<block id>.wav``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
import wave
from pathlib import Path
from typing import Any

MAX_PROJECTS = 100
MAX_BLOCKS = 300
MAX_BLOCK_CHARS = 5000
MAX_TITLE = 120
GAP_MS_MAX = 5000
_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_LOCK = threading.RLock()

Project = dict[str, Any]


class ProjectError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def text_hash(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()[:16]


def split_paragraphs(text: str) -> list[str]:
    """One paragraph per blank-line block; over-long ones at sentence ends."""
    from .chunking import chunk_text

    out: list[str] = []
    for part in re.split(r"\n\s*\n", text.strip()):
        part = part.strip()
        if part:
            out += [part] if len(part) <= 1200 else chunk_text(part, max_chunk_chars=1000)
    return out


class ProjectStore:
    def __init__(self, library_dir: Path) -> None:
        self.root = Path(library_dir) / "projects"

    def _dir(self, pid: str) -> Path:
        if not _ID_RE.match(pid):
            raise ProjectError("no_project", "No such project.", 404)
        return self.root / pid

    def _read(self, pid: str) -> Project:
        try:
            data: Project = json.loads((self._dir(pid) / "project.json").read_text("utf-8"))
            return data
        except (OSError, ValueError) as exc:
            raise ProjectError("no_project", "No such project.", 404) from exc

    def _write(self, project: Project) -> None:
        d = self._dir(project["id"])
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / ".project.json.tmp"
        tmp.write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, d / "project.json")

    # ── reading ──────────────────────────────────────────────────────────
    def overview(self, owner: str) -> list[dict[str, Any]]:
        out = []
        for d in self.root.iterdir() if self.root.is_dir() else []:
            try:
                p = self._read(d.name)
            except ProjectError:
                continue
            if p["owner"] != owner:
                continue
            blocks = [b for b in p["blocks"] if b["text"].strip()]
            ready = [b for b in blocks if self._fresh(b)]
            out.append(
                {k: p[k] for k in ("id", "title", "voice_id", "created_at", "updated_at")}
                | {
                    "blocks": len(blocks),
                    "ready": len(ready),
                    "duration_s": round(sum(b["audio"]["duration_s"] for b in ready), 1),
                }
            )
        return sorted(out, key=lambda p: -p["updated_at"])

    @staticmethod
    def _fresh(block: dict[str, Any]) -> bool:
        audio = block.get("audio")
        return audio is not None and audio["text_hash"] == text_hash(block["text"])

    def public(self, project: Project) -> Project:
        blocks = [
            {**b, "stale": bool(b.get("audio")) and not self._fresh(b)} for b in project["blocks"]
        ]
        return {**project, "blocks": blocks}

    def get(self, pid: str, owner: str) -> Project:
        project = self._read(pid)
        if project["owner"] != owner:  # the same answer as "does not exist"
            raise ProjectError("no_project", "No such project.", 404)
        return project

    # ── changing ─────────────────────────────────────────────────────────
    def create(self, owner: str, title: str, voice_id: str, text: str = "") -> Project:
        with _LOCK:
            if len(self.overview(owner)) >= MAX_PROJECTS:
                raise ProjectError("too_many_projects", f"At most {MAX_PROJECTS} projects.", 409)
            now = time.time()
            project: Project = {
                "id": uuid.uuid4().hex[:12],
                "owner": owner,
                "title": (" ".join(title.split()) or "Untitled script")[:MAX_TITLE],
                "voice_id": voice_id,
                "gap_ms": 500,
                "created_at": now,
                "updated_at": now,
                "blocks": [],
            }
            parts = split_paragraphs(text) or [""]
            project["blocks"] = self._blocks([{"text": t} for t in parts], {})
            self._write(project)
            return project

    @staticmethod
    def _blocks(new: list[dict[str, Any]], old: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        if len(new) > MAX_BLOCKS:
            raise ProjectError("too_many_blocks", f"At most {MAX_BLOCKS} paragraphs.")
        out: list[dict[str, Any]] = []
        used: set[str] = set()
        for b in new:
            text = str(b.get("text", ""))
            if len(text) > MAX_BLOCK_CHARS:
                raise ProjectError(
                    "text_too_long", f"A paragraph has at most {MAX_BLOCK_CHARS} characters."
                )
            bid = str(b.get("id") or "")
            known = old.get(bid) if bid not in used else None
            bid = bid if known else uuid.uuid4().hex[:12]
            used.add(bid)
            out.append({"id": bid, "text": text, "audio": known.get("audio") if known else None})
        return out

    def update(self, pid: str, owner: str, changes: dict[str, Any]) -> Project:
        with _LOCK:
            project = self.get(pid, owner)
            if changes.get("title") is not None:
                title = " ".join(str(changes["title"]).split())
                project["title"] = (title or "Untitled script")[:MAX_TITLE]
            if changes.get("gap_ms") is not None:
                project["gap_ms"] = max(0, min(GAP_MS_MAX, int(changes["gap_ms"])))
            if changes.get("voice_id") and changes["voice_id"] != project["voice_id"]:
                project["voice_id"] = changes["voice_id"]
                for b in project["blocks"]:  # another voice: every part is to be made again
                    b["audio"] = None
            if changes.get("blocks") is not None:
                old = {b["id"]: b for b in project["blocks"]}
                project["blocks"] = self._blocks(changes["blocks"], old)
            project["updated_at"] = time.time()
            self._write(project)
            self._drop_unused_audio(project)
            return project

    def _drop_unused_audio(self, project: Project) -> None:
        keep = {b["id"] for b in project["blocks"] if b.get("audio")}
        for wav in self._dir(project["id"]).glob("*.wav"):
            if wav.stem not in keep:
                wav.unlink(missing_ok=True)

    def attach(self, pid: str, owner: str, bid: str, item: dict[str, Any], wav: Path) -> Project:
        """Use a Library item as the audio of one paragraph (copied)."""
        with _LOCK:
            project = self.get(pid, owner)
            block = next((b for b in project["blocks"] if b["id"] == bid), None)
            if block is None:
                raise ProjectError("no_block", "That paragraph no longer exists.", 404)
            if item.get("voice_id") != project["voice_id"]:
                raise ProjectError("other_voice", "That audio is from another voice.", 409)
            dest = self._dir(pid) / f"{bid}.wav"
            tmp = dest.with_name(f".{bid}.tmp")
            shutil.copyfile(wav, tmp)
            os.replace(tmp, dest)
            block["audio"] = {
                "library_id": item["id"],
                "text_hash": text_hash(str(item.get("text", ""))),
                "duration_s": item.get("duration_s", 0),
                "engine": item.get("engine"),
                "preset": item.get("preset"),
                "take": item.get("take", 1),
                "watermark": item.get("watermark"),
                "made_at": time.time(),
            }
            project["updated_at"] = time.time()
            self._write(project)
            return project

    def delete(self, pid: str, owner: str) -> None:
        with _LOCK:
            self.get(pid, owner)
            shutil.rmtree(self._dir(pid))

    def delete_voice(self, voice_id: str) -> int:
        n = 0
        with _LOCK:
            for d in list(self.root.iterdir()) if self.root.is_dir() else []:
                try:
                    if self._read(d.name)["voice_id"] == voice_id:
                        shutil.rmtree(d)
                        n += 1
                except ProjectError:
                    continue
        return n

    # ── audio ────────────────────────────────────────────────────────────
    def block_audio(self, pid: str, owner: str, bid: str) -> bytes:
        self.get(pid, owner)
        path = self._dir(pid) / f"{bid}.wav"
        if not _ID_RE.match(bid) or not path.is_file():
            raise ProjectError("no_audio", "No audio for that paragraph yet.", 404)
        return path.read_bytes()

    def _ready_blocks(self, project: Project) -> list[dict[str, Any]]:
        blocks = [b for b in project["blocks"] if b["text"].strip()]
        if not blocks:
            raise ProjectError("empty_project", "Write something first.", 409)
        missing = [
            i + 1
            for i, b in enumerate(blocks)
            if not self._fresh(b) or not (self._dir(project["id"]) / f"{b['id']}.wav").is_file()
        ]
        if missing:
            shown = ", ".join(map(str, missing[:12])) + (" …" if len(missing) > 12 else "")
            raise ProjectError(
                "parts_missing",
                f"Not ready: paragraph {shown} has no audio for its current text. "
                "Generate it first.",
                409,
            )
        return blocks

    def export(self, pid: str, owner: str) -> tuple[Project, bytes, int]:
        """(project, joined PCM16, sample rate) with the chosen gap between parts."""
        project = self.get(pid, owner)
        parts: list[bytes] = []
        rate = 0
        for b in self._ready_blocks(project):
            with wave.open(str(self._dir(pid) / f"{b['id']}.wav"), "rb") as w:
                if rate and w.getframerate() != rate:
                    raise ProjectError("mixed_rates", "The parts have different formats.", 409)
                rate = w.getframerate()
                parts.append(w.readframes(w.getnframes()))
        gap = b"\x00\x00" * (rate * int(project["gap_ms"]) // 1000)
        return project, gap.join(parts), rate

    def captions(self, pid: str, owner: str) -> str:
        """SRT. Paragraph times are exact; the lines INSIDE a paragraph are
        spread by their length (the engines report no word times)."""
        project = self.get(pid, owner)
        out: list[str] = []
        t = 0.0
        for b in self._ready_blocks(project):
            with wave.open(str(self._dir(pid) / f"{b['id']}.wav"), "rb") as w:
                duration = w.getnframes() / w.getframerate()
            lines = caption_lines(b["text"])
            total = sum(map(len, lines)) or 1
            at = t
            for line in lines:
                end = at + duration * len(line) / total
                out.append(f"{len(out) + 1}\n{_srt_time(at)} --> {_srt_time(end)}\n{line}\n")
                at = end
            t += duration + project["gap_ms"] / 1000.0
        return "\n".join(out)


def caption_lines(text: str, width: int = 84) -> list[str]:
    from .chunking import chunk_text, split_sentences

    clean = " ".join(re.sub(r"\[[^\]]{1,30}\]", " ", text).split())  # no [laugh] / [pause 1s]
    return [c for s in split_sentences(clean) for c in chunk_text(s, max_chunk_chars=width)]


def _srt_time(seconds: float) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
