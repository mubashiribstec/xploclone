"""Reproducible Urdu speed measurement (audit P2, 2026-12-03).

The numbers in docs/URDU-ENGINE.md ("What was measured") were first taken
with ad-hoc scratch scripts. This script fixes the inputs (sentences,
decoding steps, threads, pinned weights) so anyone can re-run them on
their own CPU and compare. It loads OmniVoice exactly as the Urdu service
does (pinned revision from ``urdu_engine.server``) and writes one JSON
file with per-run timings and the process's peak RAM.

It measures SPEED and RAM only. Speaker similarity is a separate step
(``scripts/benchmark/similarity.py`` on the WAVs this writes) and
intelligibility needs Whisper, which is not in the Urdu image. Neither
ranks quality — only the blind listening test does.

Run it INSIDE the Urdu image, so the library versions and the downloaded
weights are the ones the service uses (weights come from the Compose
volume; nothing is downloaded if the service has started once):

    docker compose -f docker-compose.yml -f docker-compose.cpu.yml --profile urdu \\
      run --rm --no-deps --entrypoint python \\
      -v "$PWD/scripts/benchmark:/bench:ro" -v "$PWD/outputs/urdu:/out" \\
      urdu /bench/urdu_measure.py --reference /out/ref.wav \\
      --ref-text "exact words said in ref.wav" --out /out

Reference clip: use a SYNTHETIC voice or the owner's own clip — never the
AUD-20261023 recordings. The 2026-12-02 numbers used flite voices made with
the API image's ffmpeg (see docs/URDU-ENGINE.md, "Reproduce").
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

# The two sentences of the 2026-12-02 measurement (1.9 s and 3.6 s of speech).
SENTENCES = ("السلام علیکم۔", "آج موسم بہت اچھا ہے اور ہم سب خوش ہیں۔")


def _peak_rss_gb() -> float:
    # ru_maxrss is KiB on Linux.
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 / 1024, 2)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--reference", type=Path, required=True, help="reference WAV")
    ap.add_argument("--ref-text", required=True, help="exact transcript of the reference")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--steps", type=int, default=16, help="decoding steps (service default 16)")
    ap.add_argument("--threads", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--repeats", type=int, default=1)
    args = ap.parse_args()
    if args.reference.name.startswith("AUD-20261023"):
        raise SystemExit("Refusing the AUD-20261023 recordings: they are other people.")

    import numpy as np
    import soundfile as sf
    import torch
    from omnivoice import OmniVoice

    sys.path.insert(0, "/app")  # the Urdu image keeps the service in /app
    from urdu_engine.server import REPO_ID, REVISION, _snapshot

    torch.set_num_threads(args.threads)
    t0 = time.perf_counter()
    model = OmniVoice.from_pretrained(_snapshot(), device_map="cpu", dtype=torch.float32)
    load_s = time.perf_counter() - t0
    ref_info = sf.info(str(args.reference))
    prompt = model.create_voice_clone_prompt(ref_audio=str(args.reference), ref_text=args.ref_text)

    args.out.mkdir(parents=True, exist_ok=True)
    runs = []
    for i, text in enumerate(SENTENCES, start=1):
        for r in range(1, args.repeats + 1):
            started = time.perf_counter()
            audio = model.generate(
                text=text, language="ur", voice_clone_prompt=prompt, num_step=args.steps
            )[0]
            gen_s = time.perf_counter() - started
            samples = np.asarray(audio, dtype=np.float32).reshape(-1)
            sr = int(getattr(model, "sampling_rate", 24000))
            audio_s = len(samples) / sr
            name = f"urdu-s{i}-r{r}.wav"
            sf.write(str(args.out / name), samples, sr)
            runs.append(
                {
                    "sentence": i,
                    "repeat": r,
                    "audio_s": round(audio_s, 2),
                    "gen_s": round(gen_s, 1),
                    "rtf": round(gen_s / audio_s, 1) if audio_s else None,
                    "file": name,
                }
            )
            print(f"sentence {i} repeat {r}: {audio_s:.1f} s audio in {gen_s:.1f} s", flush=True)

    result = {
        "date_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": REPO_ID,
        "revision": REVISION,
        "torch": torch.__version__,
        "cpu": platform.processor() or platform.machine(),
        "cpu_count": os.cpu_count(),
        "threads": args.threads,
        "steps": args.steps,
        "reference_s": round(ref_info.frames / ref_info.samplerate, 1),
        "load_s": round(load_s, 1),
        "peak_rss_gb": _peak_rss_gb(),
        "runs": runs,
    }
    (args.out / "urdu-measure.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps({k: v for k, v in result.items() if k != "runs"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
