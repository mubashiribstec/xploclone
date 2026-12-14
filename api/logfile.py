"""JSON-lines log files for the portal's Logs page (2026-12-07).

Each service writes its own folder (a Docker volume per service): one file
per day, ``<service>-YYYY-MM-DD.jsonl``, the last 7 days kept. The API mounts
the other services' folders read-only and serves them to the Logs page — no
Docker socket anywhere (that would give the API root on the host).

Records are the same JSON the service prints to stdout (``docker logs`` still
works). Nothing here adds content: text, audio, transcripts, keys and
passwords are never logged by the callers (see api/logging_config.py), and
``?key=`` values are redacted before a record is formatted.

The same file is copied to ``urdu_engine/logfile.py`` (separate image);
``tests/test_logs.py`` checks the two copies are identical.
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

KEEP_DAYS = 7


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str = "") -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if self.service:
            payload["service"] = self.service
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        return json.dumps(payload, ensure_ascii=False)


class DailyJsonlHandler(logging.Handler):
    """Append records to ``<dir>/<service>-<UTC date>.jsonl``; drop files
    older than KEEP_DAYS when the day changes."""

    def __init__(self, directory: str | Path, service: str) -> None:
        super().__init__()
        self.dir = Path(directory)
        self.service = service
        self._day = ""
        self.setFormatter(JsonFormatter(service))

    def _path_for(self, day: str) -> Path:
        return self.dir / f"{self.service}-{day}.jsonl"

    def _prune(self, today: datetime) -> None:
        cutoff = (today - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
        for p in self.dir.glob(f"{self.service}-*.jsonl"):
            day = p.stem[len(self.service) + 1 :]
            if day < cutoff:
                p.unlink(missing_ok=True)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            now = datetime.now(UTC)
            day = now.strftime("%Y-%m-%d")
            if day != self._day:
                self.dir.mkdir(parents=True, exist_ok=True)
                self._prune(now)
                self._day = day
            with open(self._path_for(day), "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:  # noqa: BLE001 — logging must never break a request
            self.handleError(record)


def attach_file_logging(logger: logging.Logger, service: str) -> Path | None:
    """Add the daily file handler if XPLOCLONE_LOG_DIR is set (idempotent)."""
    directory = os.environ.get("XPLOCLONE_LOG_DIR", "").strip()
    if not directory:
        return None
    if not any(isinstance(h, DailyJsonlHandler) for h in logger.handlers):
        logger.addHandler(DailyJsonlHandler(directory, service))
    return Path(directory)


def started_at_iso() -> str:
    return datetime.fromtimestamp(time.time(), UTC).isoformat(timespec="seconds")
