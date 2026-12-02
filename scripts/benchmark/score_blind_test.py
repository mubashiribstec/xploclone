"""Score a blind test built by generate_benchmark.py (audit P1-1, 2026-12-03).

Usage:
    python scripts/benchmark/score_blind_test.py --dir outputs/blind-test \
        --target A --comparator C [--scores extra-sheet.csv ...] [--json out.json]

Reads ``manifest.csv`` (private mapping), ``listeners.csv`` (listener ->
role: owner / native-us / native-gb / other) and every filled score sheet
(``score-sheet*.csv`` in --dir, plus any --scores). Rows with no listener
are ignored. Prints a Markdown summary and optionally writes JSON.

Gate rules (docs/BENCHMARK-500M-BLIND-TEST.md, docs/BENCHMARK.md):
- naturalness: target beats comparator on >= 7 of the 10 scripts per
  variant (mean listener score per script; a tie is not a win);
- accent arm: >= 3/4 of the native listeners of that accent hear the
  target's clips of that variant as that accent (per-listener majority);
  fewer than 2 native listeners -> "insufficient listeners", never a pass;
- too clean: a target clip is flagged when most of its raters say yes;
  any flag fails the gate;
- the owner's "sounds like me" is reported on its own, never averaged in.
SIM, WER and the acoustic profile are separate columns, measured with
similarity.py / acoustic_profile.py — WER never ranks versions.
Nothing here invents a number: a missing score stays missing.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

ACCENT_OF = {"en-us": "us", "en-gb": "gb"}
WINS_NEEDED = 7
ACCENT_SHARE_NEEDED = 0.75
MIN_NATIVES = 2


def _read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as fh:
        return [{k: (v or "").strip() for k, v in row.items()} for row in csv.DictReader(fh)]


def _yes(value: str) -> bool | None:
    v = value.lower()
    if v in {"yes", "y", "1", "true"}:
        return True
    if v in {"no", "n", "0", "false"}:
        return False
    return None


def score(
    manifest: list[dict[str, str]],
    listeners: dict[str, str],
    scores: list[dict[str, str]],
    target: str,
    comparator: str,
) -> dict[str, Any]:
    clip = {row["blind_id"]: row for row in manifest}
    sources = {row["source"] for row in manifest}
    for name in (target, comparator):
        if name not in sources:
            raise SystemExit(f"Source {name!r} is not in the manifest ({sorted(sources)}).")
    rated = [r for r in scores if r.get("listener") and r.get("blind_id") in clip]
    unknown = sorted({r["listener"] for r in rated} - set(listeners))
    if unknown:
        raise SystemExit(f"Listeners missing from listeners.csv: {unknown}")

    # Naturalness: mean per (variant, script, source) over all raters.
    nat: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for r in rated:
        c = clip[r["blind_id"]]
        if c["arm"] == "main" and r.get("naturalness_1_5"):
            value = float(r["naturalness_1_5"])
            if not 1 <= value <= 5:
                raise SystemExit(f"Naturalness out of range in {r}")
            nat[(c["variant"], c["script_id"], c["source"])].append(value)
    result: dict[str, Any] = {"target": target, "comparator": comparator, "variants": {}}
    variants = sorted({c["variant"] for c in manifest})
    gate_ok = True
    for variant in variants:
        scripts = sorted(
            {c["script_id"] for c in manifest if c["variant"] == variant and c["arm"] == "main"}
        )
        wins = ties = losses = unscored = 0
        for sid in scripts:
            t, k = nat.get((variant, sid, target)), nat.get((variant, sid, comparator))
            if not t or not k:
                unscored += 1
            elif mean(t) > mean(k):
                wins += 1
            elif mean(t) == mean(k):
                ties += 1
            else:
                losses += 1
        nat_pass = unscored == 0 and wins >= WINS_NEEDED and len(scripts) >= 10

        # Accent arm: per native listener, majority answer on the target's clips.
        accent = ACCENT_OF.get(variant)
        per_listener: dict[str, list[str]] = defaultdict(list)
        for r in rated:
            c = clip[r["blind_id"]]
            if c["source"] != target or c["variant"] != variant:
                continue
            answer = r.get("accent_us_gb_neither_pakistani", "").lower()
            if answer and listeners[r["listener"]] == f"native-{accent}":
                per_listener[r["listener"]].append(answer)
        correct = sum(
            1 for a in per_listener.values() if a.count(accent or "") * 2 > len(a)
        )  # strict majority
        n_natives = len(per_listener)
        if accent is None:
            accent_status = "not applicable"
        elif n_natives < MIN_NATIVES:
            accent_status = "insufficient listeners"
        else:
            accent_status = "pass" if correct / n_natives >= ACCENT_SHARE_NEEDED else "fail"

        # Too clean: majority yes per target clip.
        votes: dict[str, list[bool]] = defaultdict(list)
        for r in rated:
            c = clip[r["blind_id"]]
            yes = _yes(r.get("too_clean_lifeless_yes_no", ""))
            if c["source"] == target and c["variant"] == variant and yes is not None:
                votes[r["blind_id"]].append(yes)
        flagged = sorted(b for b, v in votes.items() if sum(v) * 2 > len(v))

        owner = [
            _yes(r.get("sounds_like_owner_yes_no", ""))
            for r in rated
            if listeners[r["listener"]] == "owner"
            and clip[r["blind_id"]]["source"] == target
            and clip[r["blind_id"]]["variant"] == variant
        ]
        owner_votes = [v for v in owner if v is not None]
        ok = nat_pass and accent_status == "pass" and not flagged
        gate_ok = gate_ok and ok
        result["variants"][variant] = {
            "scripts": len(scripts),
            "wins": wins,
            "ties": ties,
            "losses": losses,
            "unscored": unscored,
            "naturalness_pass": nat_pass,
            "accent": {
                "status": accent_status,
                "native_listeners": n_natives,
                "heard_as_intended": correct,
            },
            "too_clean_flagged_clips": flagged,
            "owner_sounds_like_me": {
                "yes": sum(owner_votes),
                "of": len(owner_votes),
            },
            "listener_gate_pass": ok,
        }
    result["listener_gate_pass"] = gate_ok
    result["note"] = (
        "Listener columns only. Gate 1 also needs SIM >= 0.80 (ECAPA-TDNN, "
        "similarity.py) and no acoustic too-clean flag (acoustic_profile.py)."
    )
    return result


def to_markdown(result: dict[str, Any]) -> str:
    lines = [
        f"## Blind test: {result['target']} vs {result['comparator']}",
        "",
        "| Variant | Wins / ties / losses (unscored) | Naturalness | Accent | Too-clean clips "
        "| Owner: sounds like me | Listener gate |",
        "|---|---|---|---|---|---|---|",
    ]
    for variant, v in result["variants"].items():
        a = v["accent"]
        lines.append(
            f"| {variant} | {v['wins']} / {v['ties']} / {v['losses']} ({v['unscored']}) "
            f"| {'pass' if v['naturalness_pass'] else 'fail'} "
            f"| {a['status']} ({a['heard_as_intended']}/{a['native_listeners']}) "
            f"| {len(v['too_clean_flagged_clips'])} "
            f"| {v['owner_sounds_like_me']['yes']}/{v['owner_sounds_like_me']['of']} "
            f"| {'PASS' if v['listener_gate_pass'] else 'FAIL'} |"
        )
    lines += ["", result["note"]]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", required=True, type=Path)
    ap.add_argument("--target", required=True)
    ap.add_argument("--comparator", required=True)
    ap.add_argument("--scores", action="append", default=[], type=Path)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    manifest = _read_csv(args.dir / "manifest.csv")
    listeners = {r["listener"]: r["role"] for r in _read_csv(args.dir / "listeners.csv")}
    sheets = sorted(args.dir.glob("score-sheet*.csv")) + list(args.scores)
    scores = [row for sheet in sheets for row in _read_csv(sheet)]
    result = score(manifest, listeners, scores, args.target, args.comparator)
    print(to_markdown(result))
    if args.json:
        args.json.write_text(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
