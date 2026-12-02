"""Private voice data must never be committed (2026-12-02: a test
transcript, api/reference/mubashir-ur.txt, slipped in because .gitignore
only covered audio extensions)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(
    not shutil.which("git") or not (ROOT / ".git").exists(), reason="needs a git checkout"
)
def test_reference_folder_tracks_only_readme_and_gitkeep() -> None:
    tracked = subprocess.run(
        ["git", "ls-files", "api/reference"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    assert sorted(tracked) == ["api/reference/.gitkeep", "api/reference/README.md"]


def test_reference_folder_is_ignored_for_new_files(tmp_path: Path) -> None:
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("needs a git checkout")
    for name in ("mubashir-ur.txt", "mubashir-en-us.wav", "anything.m4a"):
        r = subprocess.run(
            ["git", "check-ignore", "-q", f"api/reference/{name}"], cwd=ROOT, check=False
        )
        assert r.returncode == 0, f"api/reference/{name} is not git-ignored"
