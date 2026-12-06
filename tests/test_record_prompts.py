"""The Record page's prompts stay in sync with the recording scripts and
cover the sounds they claim to (2026-12-03)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARAKAT = re.compile("[ً-ْٰ]")


def _prompts(variant: str) -> list[dict[str, object]]:
    return json.loads((ROOT / "api" / "prompts" / f"{variant}.json").read_text("utf-8"))["prompts"]


def test_prompt_files_are_not_stale() -> None:
    r = subprocess.run(
        [sys.executable, "scripts/record/build_prompts.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr


def test_every_prompt_has_text_transcript_and_a_unique_id() -> None:
    for variant in ("en-us", "en-gb", "ur"):
        prompts = _prompts(variant)
        ids = [p["id"] for p in prompts]
        assert len(ids) == len(set(ids)), variant
        for p in prompts:
            assert str(p["text"]).strip() and str(p["transcript"]).strip(), p["id"]
            assert p["kind"] in ("vowel", "sentence", "long")
            assert "/" not in str(p["text"]) or p["kind"] == "long", p["id"]


def test_urdu_prompts_cover_every_aspirate_and_rare_letter() -> None:
    text = HARAKAT.sub("", " ".join(str(p["transcript"]) for p in _prompts("ur")))
    for unit in ["بھ", "پھ", "تھ", "ٹھ", "جھ", "چھ", "دھ", "ڈھ", "کھ", "گھ", "ڑھ"]:
        assert unit in text, unit
    for letter in "ٹڈڑںژغقخثذظصضطع":
        assert letter in text, letter
    # every Urdu prompt (except the sustained vowels) has a Roman gloss
    missing = [p["id"] for p in _prompts("ur") if p["kind"] != "vowel" and not p.get("roman")]
    assert missing == []


def test_english_sound_coverage_sentences_are_in_both_accents() -> None:
    for variant in ("en-us", "en-gb"):
        texts = {str(p["text"]) for p in _prompts(variant)}
        assert "The boy enjoyed his choice of toys, and his voice was full of joy." in texts
        assert "Television decisions are usually made with precision, not by confusion." in texts
        # the accent minimal set (section F) is unchanged
        assert "I like tomato soup, but I never put herb in it." in texts
