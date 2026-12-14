"""Log files for the portal's Logs page (2026-12-07)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from api import logs_read
from api.logfile import DailyJsonlHandler
from tests.conftest import AUTH

ROOT = Path(__file__).resolve().parents[1]
ADMIN = {**AUTH, "X-XploClone-Role": "admin"}


def test_all_copies_are_identical() -> None:
    a = (ROOT / "api" / "logfile.py").read_text()
    for service in ("urdu_engine", "qwen_engine"):
        assert (ROOT / service / "logfile.py").read_text() == a


def _write(tmp_path: Path, service: str) -> logging.Logger:
    log = logging.getLogger(f"test-{service}-{tmp_path.name}")
    log.handlers = [DailyJsonlHandler(tmp_path, service)]
    log.setLevel(logging.INFO)
    log.propagate = False
    return log


def test_daily_files_and_filters(tmp_path, monkeypatch) -> None:
    log = _write(tmp_path, "api")
    log.info("request", extra={"fields": {"path": "/health", "status": 200}})
    log.info("job started", extra={"fields": {"job_id": "aaaa1111", "chars": 10}})
    log.warning("job watchdog", extra={"fields": {"job_id": "aaaa1111", "reason": "x"}})
    log.info("job started", extra={"fields": {"job_id": "bbbb2222"}})
    files = list(tmp_path.glob("api-*.jsonl"))
    assert len(files) == 1
    first = json.loads(files[0].read_text().splitlines()[0])
    assert first["service"] == "api" and first["msg"] == "request"

    monkeypatch.setattr(logs_read, "service_dirs", lambda: {"api": tmp_path})
    lines = logs_read.read("api")["lines"]
    assert [x["msg"] for x in lines] == ["job started", "job watchdog", "job started"]  # no pings
    assert len(logs_read.read("api", include_health=True)["lines"]) == 4
    assert [x["msg"] for x in logs_read.read("api", level="WARNING")["lines"]] == ["job watchdog"]
    assert len(logs_read.read("api", job_id="aaaa1111")["lines"]) == 2
    assert len(logs_read.read("api", query="BBBB2222")["lines"]) == 1
    assert len(logs_read.read("api", limit=1)["lines"]) == 1


def test_old_files_are_pruned(tmp_path) -> None:
    (tmp_path / "api-2000-01-01.jsonl").write_text("{}\n")
    log = _write(tmp_path, "api")
    log.info("hello")
    assert not (tmp_path / "api-2000-01-01.jsonl").exists()


def test_logs_endpoint_is_admin_only(client, tmp_path, monkeypatch) -> None:
    import api.access as access

    monkeypatch.setattr(access, "member_exists", lambda name: name == "ali")
    monkeypatch.setattr(logs_read, "service_dirs", lambda: {"urdu": tmp_path})
    _write(tmp_path, "urdu").info("job done", extra={"fields": {"job_id": "cccc3333"}})
    member = {**AUTH, "X-XploClone-Role": "member", "X-XploClone-User": "ali"}
    assert client.get("/v1/logs?service=urdu", headers=member).status_code == 403
    r = client.get("/v1/logs?service=urdu", headers=ADMIN)
    assert r.status_code == 200 and r.json()["lines"][0]["msg"] == "job done"
    assert client.get("/v1/logs?service=nope", headers=ADMIN).status_code == 400
    d = client.get("/v1/logs/download?service=urdu", headers=ADMIN)
    assert d.status_code == 200 and b"job done" in d.content
