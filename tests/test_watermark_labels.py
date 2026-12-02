"""Watermark labels are per engine and never describe another engine's
output (audit P0-1, 2026-12-03). Survival itself is measured on real audio
with scripts/benchmark/watermark_survival.py (see docs/BUILD-LOG.md)."""

from __future__ import annotations

import sys
import types

import numpy as np
import pytest

import api.engine as engine
from api.engine import REGISTRY, mark_pcm16
from tests.conftest import AUTH


@pytest.fixture()
def no_perth(monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(engine, "_PERTH", False)  # embedder unavailable


@pytest.fixture()
def fake_perth(monkeypatch):  # type: ignore[no-untyped-def]
    calls: list[int] = []

    class FakeWatermarker:
        def apply_watermark(self, signal, sample_rate):  # type: ignore[no-untyped-def]
            calls.append(sample_rate)
            return signal * 0.5  # visible change, so the test can see it ran

    mod = types.ModuleType("perth")
    mod.PerthImplicitWatermarker = FakeWatermarker  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "perth", mod)
    monkeypatch.setattr(engine, "_PERTH", None)  # load lazily from the fake
    return calls


def test_english_label_follows_the_engine(monkeypatch) -> None:
    monkeypatch.setattr(REGISTRY, "engine_name", "nano")
    assert REGISTRY.watermark_label("mubashir-en-us") == "perth-preserved"  # measured
    monkeypatch.setattr(REGISTRY, "engine_name", "turbo")
    assert REGISTRY.watermark_label("mubashir-en-us") == "perth-unverified"  # not measured on GPU


def test_urdu_without_a_marker_says_none(no_perth) -> None:
    assert REGISTRY.watermark_label("mubashir-ur") == "none"
    pcm = (np.ones(100) * 1000).astype("<i2").tobytes()
    assert mark_pcm16(pcm, 24000) is None  # nothing applied, nothing claimed


def test_urdu_audio_is_marked_when_perth_is_present(fake_perth) -> None:
    pcm = (np.ones(100) * 1000).astype("<i2").tobytes()
    marked = mark_pcm16(pcm, 24000)
    assert marked is not None and marked != pcm
    assert fake_perth == [24000]
    assert REGISTRY.watermark_label("mubashir-ur") == "perth-preserved"


def test_urdu_response_header_never_borrows_the_english_label(
    client, no_perth, monkeypatch
) -> None:
    from tests.test_urdu_engine import FakeUrdu, _install_clip

    ref = REGISTRY.ref_dir
    monkeypatch.setattr(REGISTRY, "urdu", FakeUrdu())
    for name in ("synthesize", "synthesize_one", "ensure_loaded", "has_reference"):
        monkeypatch.setattr(
            REGISTRY, name, types.MethodType(getattr(engine.EngineRegistry, name), REGISTRY)
        )
    ref.mkdir(parents=True, exist_ok=True)
    _install_clip(ref)
    try:
        r = client.post("/v1/tts", json={"voice_id": "mubashir-ur", "text": "سلام"}, headers=AUTH)
        assert r.status_code == 200, r.text
        assert r.headers["X-Watermark"] == "none"  # not the English "perth-..." label
    finally:
        for f in ("mubashir-ur.wav", "mubashir-ur.txt"):
            (ref / f).unlink(missing_ok=True)
