"""Read the services' JSON log files for the portal's Logs page (2026-12-07).

Files: ``<dir>/<service>-YYYY-MM-DD.jsonl`` written by ``api/logfile.py`` (API
and Urdu) and ``web/lib/server-log.ts`` (web). The API's own folder is
``XPLOCLONE_LOG_DIR``; the others are mounted read-only and listed in
``XPLOCLONE_LOG_DIRS`` as ``urdu=/logs-urdu,web=/logs-web``. Only the last 7
days are read. Lines that are not JSON are shown as plain messages.
"""

from __future__ import annotations

import json
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import SETTINGS
from .logfile import KEEP_DAYS

SERVICES = ("api", "urdu", "qwen", "web")
LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
MAX_LINES = 2000


def service_dirs() -> dict[str, Path]:
    dirs: dict[str, Path] = {}
    if SETTINGS.log_dir:
        dirs["api"] = Path(SETTINGS.log_dir)
    for part in SETTINGS.log_dirs_other.split(","):
        name, _, path = part.partition("=")
        if name.strip() in SERVICES and path.strip():
            dirs[name.strip()] = Path(path.strip())
    return dirs


def files_for(service: str, days: int = KEEP_DAYS) -> list[Path]:
    """The service's log files of the last ``days`` days, oldest first."""
    folder = service_dirs().get(service)
    if folder is None or not folder.is_dir():
        return []
    cutoff = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%d")
    out = []
    for p in sorted(folder.glob(f"{service}-*.jsonl")):
        day = p.stem[len(service) + 1 :]
        if day >= cutoff:
            out.append(p)
    return out


def _parse(line: str) -> dict[str, Any]:
    try:
        record = json.loads(line)
        if isinstance(record, dict):
            return record
    except ValueError:
        pass
    return {"level": "INFO", "msg": line.rstrip("\n")}


def _is_health_ping(record: dict[str, Any]) -> bool:
    return record.get("msg") == "request" and str(record.get("path", "")) in (
        "/health",
        "/api/health",
    )


def read(
    service: str,
    level: str = "",
    job_id: str = "",
    query: str = "",
    limit: int = 200,
    include_health: bool = False,
) -> dict[str, Any]:
    """The newest ``limit`` matching records (oldest first in the result)."""
    if service not in SERVICES:
        raise ValueError("unknown service")
    floor = LEVELS.get(level.upper(), 0) if level else 0
    needle = query.lower().strip()
    want = max(1, min(limit, MAX_LINES))
    files = files_for(service)
    kept: list[dict[str, Any]] = []
    # Newest day first, and stop as soon as there are enough lines: the page
    # asks every 3 s, and reading all 7 days each time grew with the logs.
    for path in reversed(files):
        day: deque[dict[str, Any]] = deque(maxlen=want - len(kept))
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    record = _parse(line)
                    if not include_health and _is_health_ping(record):
                        continue
                    if floor and LEVELS.get(str(record.get("level", "INFO")).upper(), 20) < floor:
                        continue
                    if job_id and record.get("job_id") != job_id:
                        continue
                    if needle and needle not in line.lower():
                        continue
                    day.append(record)
        except OSError:
            continue
        kept = [*day, *kept]
        if len(kept) >= want:
            break
    return {
        "service": service,
        "available": service in service_dirs(),
        "files": [p.name for p in files],
        "lines": kept,
    }


def download_text(service: str, day: str = "") -> tuple[str, str]:
    """(filename, raw text) of one day's file (today if not given)."""
    if service not in SERVICES:
        raise ValueError("unknown service")
    files = files_for(service)
    if day:
        files = [p for p in files if p.stem.endswith(day)]
    if not files:
        raise FileNotFoundError(service)
    path = files[-1]
    return path.name, path.read_text(encoding="utf-8", errors="replace")
