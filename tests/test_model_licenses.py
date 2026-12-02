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
    from urdu_engine.server import REPO_ID as URDU_REPO_ID
    from urdu_engine.server import REVISION as URDU_REVISION

    settings = Settings()
    return {
        REPO_ID: settings.chatterbox_revision,
        REPO_ID_NANO: settings.chatterbox_nano_revision,
        URDU_REPO_ID: URDU_REVISION,
    }


def test_every_repo_id_in_the_code_is_covered() -> None:
    found: set[str] = set()
    for path in [*ROOT.glob("api/*.py"), *ROOT.glob("urdu_engine/*.py")]:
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
