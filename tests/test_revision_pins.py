"""Audit P1-2: an EMPTY revision variable must still resolve to the pin
(Compose env_file turns ``NAME=`` into ""; the manual path copies
.env.example, which used to leave the Nano revision empty)."""

from __future__ import annotations

import runpy
from pathlib import Path

import pytest

CONFIG = Path(__file__).resolve().parents[1] / "api" / "config.py"


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_revision_variables_resolve_to_the_pins(monkeypatch, value: str) -> None:
    monkeypatch.setenv("XPLOCLONE_CHATTERBOX_NANO_REVISION", value)
    monkeypatch.setenv("XPLOCLONE_CHATTERBOX_REVISION", value)
    cfg = runpy.run_path(str(CONFIG))  # fresh module: Settings defaults re-evaluated
    settings = cfg["Settings"]()
    assert settings.chatterbox_nano_revision == cfg["NANO_REVISION_PIN"]
    assert settings.chatterbox_revision == cfg["TURBO_REVISION_PIN"]


def test_an_explicit_revision_still_wins(monkeypatch) -> None:
    monkeypatch.setenv("XPLOCLONE_CHATTERBOX_NANO_REVISION", "a" * 40)
    cfg = runpy.run_path(str(CONFIG))
    assert cfg["Settings"]().chatterbox_nano_revision == "a" * 40


def test_env_example_pins_both_revisions() -> None:
    lines = (CONFIG.parents[1] / ".env.example").read_text().splitlines()
    values = dict(
        line.split("=", 1) for line in lines if line and not line.startswith("#") and "=" in line
    )
    assert (
        values["XPLOCLONE_CHATTERBOX_NANO_REVISION"] == "71ccd1d0081b430592cea481f4307e764e07bc64"
    )
    assert values["XPLOCLONE_CHATTERBOX_REVISION"] == "749d1c1a46eb10492095d68fbcf55691ccf137cd"
