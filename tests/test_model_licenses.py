"""Licence inventory gate (handover gap: "CI-gated licence inventory").

Fails when the code can download a model that has no licence record, when
a pinned revision in the code differs from the inventory, or when a record
is incomplete. Commercial use is recorded explicitly — never assumed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = json.loads((ROOT / "api" / "model_licenses.json").read_text(encoding="utf-8"))
RECORDS = {m["id"]: m for m in INVENTORY["models"]}
REQUIRED = {
    "id",
    "role",
    "revision",
    "code_license",
    "weights_license",
    "commercial_use",
    "source",
    "verified",
}
REPO_ID_RE = re.compile(r'^\s*REPO_ID(?:_NANO)?\s*=\s*"([^"]+)"', re.MULTILINE)


def _code_models() -> dict[str, str]:
    """Model repo id -> pinned revision, read from the code itself."""
    from api.config import Settings
    from api.engine import REPO_ID, REPO_ID_NANO
    from qwen_engine.server import REPO_ID as QWEN_REPO_ID
    from qwen_engine.server import REVISION as QWEN_REVISION
    from urdu_engine.server import REPO_ID as URDU_REPO_ID
    from urdu_engine.server import REVISION as URDU_REVISION

    settings = Settings()
    return {
        REPO_ID: settings.chatterbox_revision,
        REPO_ID_NANO: settings.chatterbox_nano_revision,
        URDU_REPO_ID: URDU_REVISION,
        QWEN_REPO_ID: QWEN_REVISION,
    }


def test_every_repo_id_in_the_code_is_covered() -> None:
    found: set[str] = set()
    for path in [
        *ROOT.glob("api/*.py"),
        *ROOT.glob("urdu_engine/*.py"),
        *ROOT.glob("qwen_engine/*.py"),
    ]:
        found.update(REPO_ID_RE.findall(path.read_text(encoding="utf-8")))
    missing = found - RECORDS.keys()
    assert not missing, f"models without a licence record: {sorted(missing)}"


@pytest.mark.parametrize(("repo", "revision"), sorted(_code_models().items()))
def test_pinned_revision_matches_inventory(repo: str, revision: str) -> None:
    assert repo in RECORDS, f"{repo} has no licence record"
    assert RECORDS[repo]["revision"] == revision, f"{repo}: code pins {revision}"


@pytest.mark.parametrize("record", INVENTORY["models"], ids=lambda m: m["id"])
def test_records_are_complete(record: dict[str, object]) -> None:
    assert REQUIRED <= record.keys()
    assert isinstance(record["commercial_use"], bool)
    assert re.fullmatch(r"[0-9a-f]{40}", str(record["revision"]))
    if not record["commercial_use"]:
        assert record.get("notes"), "non-commercial models must say what that means here"


def test_human_readable_doc_lists_every_model() -> None:
    doc = (ROOT / "docs" / "MODEL-LICENSES.md").read_text(encoding="utf-8")
    for repo in RECORDS:
        assert repo in doc


# Code pins (audit P2): the Chatterbox and PerTh source commits must be the
# same in pyproject.toml, uv.lock and the CPU image, and the licence doc
# must name those commits. LICENSE at both commits re-read 2026-12-03: MIT.
CODE_PINS = {
    "chatterbox": "5de7a54aa4e5e2baadb0182dde554908b48b85c2",
    "Perth": "ff1c8ac55a976971245cdd53c18d6131ca00d993",
}


@pytest.mark.parametrize("repo", sorted(CODE_PINS))
def test_code_git_pins_agree_everywhere(repo: str) -> None:
    commit = CODE_PINS[repo]
    url = f"github.com/resemble-ai/{repo}.git"
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    cpu = (ROOT / "Dockerfile.cpu").read_text(encoding="utf-8")
    pins = re.findall(re.escape(url) + r"[@?#][^\"\s]*?([0-9a-f]{40})", lock + cpu)
    assert pins and set(pins) == {commit}, pins
    if repo == "chatterbox":
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert f"{url}@{commit}" in pyproject
    doc = " ".join((ROOT / "docs" / "MODEL-LICENSES.md").read_text(encoding="utf-8").split())
    assert f"resemble-ai/{repo}` (`{commit[:7]}`, MIT" in doc
