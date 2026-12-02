"""Blind-test harness (PLAN-v2 §9.2) — manifest, randomisation, score sheet.

Usage (any number of versions, audit P1-1, 2026-12-03):
    python scripts/benchmark/generate_benchmark.py \
        --source A=outputs/turbo --source B=outputs/full-500m \
        --source C=outputs/elevenlabs-v4-turbo --out outputs/blind-test

Legacy two-source form (still accepted):
    --xploclone-dir outputs/xploclone --elevenlabs-dir outputs/elevenlabs

Input files are WAVs named ``<variant>_<id>.wav`` — ``en-us_03.wav`` for
the script set, ``en-gb_A-bath.wav`` for the accent arm — as written by
``scripts/benchmark/generate_clips.py``. ElevenLabs clips are made with
the owner's own key, outside this repo; this harness never reads or
stores an API key.

Writes to ``--out``:
- ``clips/clip-NNN.wav``: blind IDs, audio rewritten into a fresh WAV
  (no metadata chunks, no revealing file names), order shuffled.
- ``manifest.csv`` — PRIVATE: blind_id -> source, variant, script id,
  audio hash. The only place the truth lives; do not show it to
  listeners until scoring is done, then publish it with the results.
- ``score-sheet.csv`` — for listeners: blind ID only (no source, no
  variant — telling a listener which accent a clip is meant to be would
  bias the accent question). Columns: naturalness 1-5, accent, sounds
  like the owner, too clean / lifeless, notes. Accent-arm clips only
  ask the accent question.
- ``listeners.csv`` — one row per listener: id + role (owner,
  native-us, native-gb, other). Fill it in; the scorer needs the roles.

Score with ``scripts/benchmark/score_blind_test.py``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import random
import wave
from pathlib import Path

SCORE_FIELDS = [
    "blind_id",
    "arm",
    "listener",
    "naturalness_1_5",
    "accent_us_gb_neither_pakistani",
    "sounds_like_owner_yes_no",
    "too_clean_lifeless_yes_no",
    "notes",
]
MANIFEST_FIELDS = ["blind_id", "arm", "variant", "script_id", "source", "source_file", "audio_hash"]


def _rewrite_wav(src: Path, dst: Path) -> str:
    """Copy audio samples into a fresh WAV (drops metadata/chunks)."""
    with wave.open(str(src), "rb") as inp:
        params = inp.getparams()
        frames = inp.readframes(inp.getnframes())
    with wave.open(str(dst), "wb") as out:
        out.setparams(params)
        out.writeframes(frames)
    return hashlib.sha256(frames).hexdigest()[:16]


def _parse_name(wav: Path) -> tuple[str, str, str]:
    """``en-us_03`` -> (variant, script id, arm)."""
    variant, sep, script_id = wav.stem.partition("_")
    if not sep or not variant or not script_id:
        raise SystemExit(f"Bad clip name {wav.name}: expected <variant>_<id>.wav")
    arm = "accent" if script_id.startswith("A-") else "main"
    return variant, script_id, arm


def build_blind_test(sources: dict[str, Path], out: Path, seed: int = 20261030) -> Path:
    if len(sources) < 2:
        raise SystemExit("A blind test needs at least two sources.")
    clips_dir = out / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, str]] = []
    keys: dict[str, set[tuple[str, str]]] = {}
    for source, source_dir in sources.items():
        wavs = sorted(source_dir.glob("*.wav"))
        if not wavs:
            raise SystemExit(f"No WAV files in {source_dir} (source {source}).")
        keys[source] = set()
        for wav in wavs:
            variant, script_id, arm = _parse_name(wav)
            keys[source].add((variant, script_id))
            entries.append(
                {
                    "path": str(wav),
                    "source": source,
                    "variant": variant,
                    "script_id": script_id,
                    "arm": arm,
                }
            )
    # Same text for every version, or the comparison is unfair.
    first = next(iter(keys.values()))
    for source, k in keys.items():
        if k != first:
            missing = sorted(first ^ k)[:5]
            raise SystemExit(f"Source {source} does not cover the same clips (e.g. {missing}).")
    rng = random.Random(seed)
    rng.shuffle(entries)
    manifest: list[dict[str, str]] = []
    for i, entry in enumerate(entries, start=1):
        blind_id = f"clip-{i:03d}"
        audio_hash = _rewrite_wav(Path(entry["path"]), clips_dir / f"{blind_id}.wav")
        manifest.append(
            {
                "blind_id": blind_id,
                "arm": entry["arm"],
                "variant": entry["variant"],
                "script_id": entry["script_id"],
                "source": entry["source"],
                "source_file": Path(entry["path"]).name,
                "audio_hash": audio_hash,
            }
        )
    with open(out / "manifest.csv", "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=MANIFEST_FIELDS)
        writer.writeheader()
        writer.writerows(manifest)
    with open(out / "score-sheet.csv", "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=SCORE_FIELDS)
        writer.writeheader()
        for row in sorted(manifest, key=lambda r: r["blind_id"]):
            blank = dict.fromkeys(SCORE_FIELDS, "")
            blank["blind_id"] = row["blind_id"]
            blank["arm"] = row["arm"]  # "accent": answer the accent question only
            writer.writerow(blank)
    listeners = out / "listeners.csv"
    if not listeners.exists():
        listeners.write_text("listener,role\nowner,owner\n")
    return out / "manifest.csv"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--source", action="append", default=[], metavar="NAME=DIR", help="repeatable"
    )
    parser.add_argument("--xploclone-dir", type=Path, help="legacy: same as --source xploclone=DIR")
    parser.add_argument(
        "--elevenlabs-dir", type=Path, help="legacy: same as --source elevenlabs=DIR"
    )
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=20261030)
    args = parser.parse_args()
    sources: dict[str, Path] = {}
    for item in args.source:
        name, sep, path = item.partition("=")
        if not sep or not name or not path:
            parser.error(f"--source must be NAME=DIR, got {item!r}")
        sources[name] = Path(path)
    if args.xploclone_dir:
        sources["xploclone"] = args.xploclone_dir
    if args.elevenlabs_dir:
        sources["elevenlabs"] = args.elevenlabs_dir
    manifest = build_blind_test(sources, args.out, seed=args.seed)
    print(f"Blind test built: {manifest} (keep it private until scoring is done)")


if __name__ == "__main__":
    main()
