"""Blind-test harness and scorer (audit P1-1). Synthetic scores only — these
test the arithmetic and the blinding, they are not results."""

from __future__ import annotations

import csv
import json
import sys
import wave
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "benchmark"))

import generate_benchmark as gb  # noqa: E402
import generate_clips as gc  # noqa: E402
import score_blind_test as sb  # noqa: E402

IDS = [f"{i:02d}" for i in range(1, 11)] + ["A-bath", "A-car"]


def _wav(path: Path, value: int) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(int(value).to_bytes(2, "little", signed=True) * 160)


@pytest.fixture()
def built(tmp_path: Path) -> Path:
    for n, source in enumerate(("A", "C")):
        d = tmp_path / source
        d.mkdir()
        for variant in ("en-us", "en-gb"):
            for sid in IDS:
                _wav(d / f"{variant}_{sid}.wav", 100 + n)
    out = tmp_path / "blind"
    gb.build_blind_test({"A": tmp_path / "A", "C": tmp_path / "C"}, out)
    return out


def _rows(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def test_script_set_is_complete_and_held_out() -> None:
    items = gc.load_items(include_accent=True)
    assert len([i for i, _ in items if not i.startswith("A-")]) == 10
    assert len([i for i, _ in items if i.startswith("A-")]) == 15
    recorded = " ".join(
        p.read_text() for p in (Path(__file__).parents[1] / "docs/recording-scripts").glob("*.md")
    )
    for _, text in items[:10]:
        assert text not in recorded  # never scored on words the reference contains


def test_listener_sheet_hides_source_and_variant(built: Path) -> None:
    manifest = _rows(built / "manifest.csv")
    assert len(manifest) == 2 * 2 * len(IDS)
    sheet = _rows(built / "score-sheet.csv")
    assert "source" not in sheet[0] and "variant" not in sheet[0]
    assert {r["blind_id"] for r in sheet} == {r["blind_id"] for r in manifest}
    assert all(p.name.startswith("clip-") for p in (built / "clips").iterdir())


def test_sources_must_cover_the_same_clips(tmp_path: Path) -> None:
    for s in ("A", "C"):
        (tmp_path / s).mkdir()
        _wav(tmp_path / s / "en-us_01.wav", 1)
    _wav(tmp_path / "A" / "en-us_02.wav", 1)
    with pytest.raises(SystemExit, match="same clips"):
        gb.build_blind_test({"A": tmp_path / "A", "C": tmp_path / "C"}, tmp_path / "o")


def _fill(built: Path, nat: dict[str, float], accent_ok: int, natives: int) -> list[dict]:
    manifest = {r["blind_id"]: r for r in _rows(built / "manifest.csv")}
    listeners = {"owner": "owner"}
    for v in ("us", "gb"):
        for i in range(natives):
            listeners[f"{v}{i}"] = f"native-{v}"
    rows = []
    for bid, c in manifest.items():
        for lis, role in listeners.items():
            row = {"blind_id": bid, "listener": lis, "too_clean_lifeless_yes_no": "no"}
            if c["arm"] == "main":
                row["naturalness_1_5"] = str(nat[c["source"]] if c["script_id"] != "01" else 3)
            want = sb.ACCENT_OF[c["variant"]]
            idx = int(lis[2:]) if role.startswith("native") else 0
            row["accent_us_gb_neither_pakistani"] = want if idx < accent_ok else "neither"
            row["sounds_like_owner_yes_no"] = "yes"
            rows.append(row)
    return [listeners, rows]  # type: ignore[list-item]


def test_scorer_wins_accent_and_owner_vote(built: Path) -> None:
    listeners, rows = _fill(built, {"A": 4, "C": 3}, accent_ok=3, natives=4)
    res = sb.score(_rows(built / "manifest.csv"), listeners, rows, "A", "C")
    us = res["variants"]["en-us"]
    assert (us["wins"], us["ties"], us["losses"]) == (9, 1, 0)  # script 01 tied
    assert us["naturalness_pass"] and us["accent"]["status"] == "pass"  # 3/4 natives
    assert us["owner_sounds_like_me"]["of"] > 0
    assert res["listener_gate_pass"] is True
    json.dumps(res)
    assert "| en-us | 9 / 1 / 0 (0)" in sb.to_markdown(res)


def test_scorer_never_passes_on_too_few_natives_or_wrong_accent(built: Path) -> None:
    listeners, rows = _fill(built, {"A": 4, "C": 3}, accent_ok=1, natives=1)
    res = sb.score(_rows(built / "manifest.csv"), listeners, rows, "A", "C")
    assert res["variants"]["en-gb"]["accent"]["status"] == "insufficient listeners"
    assert res["listener_gate_pass"] is False
    listeners, rows = _fill(built, {"A": 4, "C": 3}, accent_ok=2, natives=4)
    res = sb.score(_rows(built / "manifest.csv"), listeners, rows, "A", "C")
    assert res["variants"]["en-us"]["accent"]["status"] == "fail"  # 2/4 < 3/4


def test_too_clean_majority_fails_the_gate(built: Path) -> None:
    listeners, rows = _fill(built, {"A": 5, "C": 3}, accent_ok=4, natives=4)
    manifest = {r["blind_id"]: r for r in _rows(built / "manifest.csv")}
    target = next(b for b, c in manifest.items() if c["source"] == "A" and c["variant"] == "en-us")
    for r in rows:
        if r["blind_id"] == target:
            r["too_clean_lifeless_yes_no"] = "yes"
    res = sb.score(list(manifest.values()), listeners, rows, "A", "C")
    assert res["variants"]["en-us"]["too_clean_flagged_clips"] == [target]
    assert res["variants"]["en-us"]["listener_gate_pass"] is False


def test_api_engine_refuses_a_key_on_the_command_line(monkeypatch) -> None:
    monkeypatch.delenv("XPLOCLONE_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="environment"):
        gc.ApiEngine("http://127.0.0.1:9", "default")
