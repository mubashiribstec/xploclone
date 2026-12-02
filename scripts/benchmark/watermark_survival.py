"""PerTh watermark detection + survival test (audit P0-1, 2026-12-03).

Run INSIDE the API image (it has resemble-perth, torch, torchaudio, ffmpeg):

    docker run --rm -v "$PWD:/repo" -w /repo --entrypoint python \\
        xploclone-api-cpu:0.1.0 scripts/benchmark/watermark_survival.py \\
        --wav english.wav --wav reference.wav --json out.json

For every WAV it reports PerTh's ``get_watermark`` score on the file as-is and
after the transformations audio really goes through:
- ``resample_16k``  : resample to 16 kHz and back
- ``mulaw_8k``      : the phone line — 8 kHz G.711 mu-law (XploClone's own
                      telephony codec, api/telephony_audio.py) and back
- ``mp3_128k`` / ``mp3_64k`` : ffmpeg libmp3lame round trip

A score near 1.0 = watermark detected; near 0.0 = not detected. Always run an
UNWATERMARKED control (e.g. the reference recording) next to the output: the
control must score low, or the detector proves nothing.
No number from this script is a claim about other codecs or hardware.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repo root, for api.*


def _resample(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    import torch
    import torchaudio

    if sr_in == sr_out:
        return x
    y = torchaudio.functional.resample(torch.from_numpy(x.astype(np.float32)), sr_in, sr_out)
    return y.numpy().astype(np.float32)


def _mulaw_8k(x: np.ndarray, sr: int) -> np.ndarray:
    from api.telephony_audio import float_to_pcm16, lin2ulaw, ulaw2lin

    phone = _resample(x, sr, 8000)
    decoded = ulaw2lin(lin2ulaw(float_to_pcm16(phone))).astype(np.float32) / 32768.0
    return _resample(decoded, 8000, sr)


def _mp3(x: np.ndarray, sr: int, bitrate: str) -> np.ndarray:
    with tempfile.TemporaryDirectory() as tmp:
        src, mp3, back = (Path(tmp) / n for n in ("in.wav", "x.mp3", "out.wav"))
        sf.write(src, x, sr, subtype="PCM_16")
        for cmd in (
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
             "-codec:a", "libmp3lame", "-b:a", bitrate, str(mp3)],
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(mp3),
             "-ar", str(sr), "-ac", "1", str(back)],
        ):  # fmt: skip
            subprocess.run(cmd, check=True)
        y, _ = sf.read(back, dtype="float32")
    return y


def score(path: Path) -> dict[str, object]:
    import perth

    wm = perth.PerthImplicitWatermarker()
    x, sr = sf.read(path, dtype="float32", always_2d=False)
    if x.ndim > 1:
        x = x.mean(axis=1)
    variants = {
        "original": x,
        "resample_16k": _resample(_resample(x, sr, 16000), 16000, sr),
        "mulaw_8k": _mulaw_8k(x, sr),
        "mp3_128k": _mp3(x, sr, "128k"),
        "mp3_64k": _mp3(x, sr, "64k"),
    }
    out: dict[str, object] = {
        "file": path.name,
        "sample_rate": sr,
        "seconds": round(len(x) / sr, 2),
    }
    for name, signal in variants.items():
        value = wm.get_watermark(signal, sample_rate=sr)
        out[name] = round(float(np.mean(value)), 3)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--wav", action="append", required=True, type=Path)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    results = [score(p) for p in args.wav]
    for r in results:
        print(json.dumps(r))
    if args.json:
        args.json.write_text(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
