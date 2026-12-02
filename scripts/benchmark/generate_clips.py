"""Generate the blind-test clips for ONE version (audit P1-1, 2026-12-03).

Two engines:

  api   — a running XploClone API (version A: the shipped Turbo/Nano).
          python scripts/benchmark/generate_clips.py --engine api \
              --api http://127.0.0.1:8000 --version A --out outputs/A
          The API key is read from the XPLOCLONE_API_KEY environment
          variable — never from the command line, never written anywhere.

  500m  — full ChatterboxTTS 500M loaded locally (version B). GPU host
          only (docs/BENCHMARK-500M-BLIND-TEST.md: do NOT run on the CPU VM).
          python scripts/benchmark/generate_clips.py --engine 500m \
              --revision <HF commit of ResembleAI/chatterbox> --device cuda \
              --reference ref-en-us.wav --variants en-us --version B --out outputs/B
          --revision is required: ChatterboxTTS.from_pretrained() downloads
          without a revision (unpinned), so this loads a pinned snapshot.

Version C (ElevenLabs) is generated with the owner's own key outside this
repo; name its files the same way (``<variant>_<id>.wav``).

Writes ``<out>/<variant>_<id>.wav`` for the 10 scripts (and, unless
--no-accent-arm, ``<variant>_A-<word>.wav`` for the accent minimal set)
plus ``<out>/run.json``: version, engine, revision / API health, preset,
date, reference hash, per-clip audio hash and watermark label. First take
only: an existing file is never overwritten (re-takes need --retake and
are recorded with a reason).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE / "benchmark-scripts.json"
VOICE_OF = {"en-us": "mubashir-en-us", "en-gb": "mubashir-en-gb"}


def load_items(include_accent: bool) -> list[tuple[str, str]]:
    data = json.loads(SCRIPTS.read_text())
    items = [(s["id"], s["text"]) for s in data["scripts"]]
    if include_accent:
        arm = data["accent_minimal_set"]
        items += [(f"A-{w}", arm["carrier"].format(word=w)) for w in arm["words"]]
    return items


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _api_call(base: str, path: str, key: str, body: dict[str, Any] | None = None) -> Any:
    req = urllib.request.Request(base.rstrip("/") + path, method="POST" if body else "GET")
    req.add_header("Authorization", f"Bearer {key}")
    data = None
    if body is not None:
        req.add_header("Content-Type", "application/json")
        data = json.dumps(body).encode()
    return urllib.request.urlopen(req, data=data, timeout=1800)  # noqa: S310 — local API


class ApiEngine:
    def __init__(self, base: str, preset: str, take: int = 1) -> None:
        self.key = os.environ.get("XPLOCLONE_API_KEY", "")
        if not self.key:
            raise SystemExit(
                "Set XPLOCLONE_API_KEY in the environment (never on the command line)."
            )
        self.base, self.preset, self.take = base, preset, take
        with urllib.request.urlopen(base.rstrip("/") + "/health", timeout=30) as r:  # noqa: S310
            self.health = json.load(r)

    def describe(self) -> dict[str, Any]:
        return {
            "engine": "xploclone-api",
            "api_health": {k: self.health.get(k) for k in ("version", "engines", "device")},
            "preset": self.preset,
        }

    def synth(self, variant: str, text: str) -> tuple[bytes, dict[str, str]]:
        body = {"voice_id": VOICE_OF[variant], "text": text, "format": "wav"}
        body["preset"] = self.preset
        body["take"] = self.take  # part of the API cache key: a retake is a NEW generation
        with _api_call(self.base, "/v1/tts", self.key, body) as r:
            # Header names arrive lower-case from the API; normalise them.
            headers = {k.lower(): v for k, v in r.headers.items() if k.lower().startswith("x-")}
            if headers.get("x-cache") == "hit":
                raise SystemExit("Cache hit — clear the cache (restart the API) for a first take.")
            return r.read(), headers


class Full500mEngine:
    REPO = "ResembleAI/chatterbox"

    def __init__(self, revision: str, device: str, reference: Path, prosody: dict[str, float]):
        if len(revision) < 7:
            raise SystemExit("--revision must be a Hugging Face commit hash (pin it).")
        from chatterbox.tts import ChatterboxTTS  # lazy: GPU host only
        from huggingface_hub import snapshot_download

        files = ["ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors"]
        files += ["tokenizer.json", "conds.pt"]
        local = snapshot_download(self.REPO, revision=revision, allow_patterns=files)
        self.model = ChatterboxTTS.from_local(Path(local), device)
        self.revision, self.device, self.reference, self.prosody = (
            revision,
            device,
            reference,
            prosody,
        )

    def describe(self) -> dict[str, Any]:
        import torch

        gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none"
        return {
            "engine": "chatterbox-500m",
            "repo": self.REPO,
            "revision": self.revision,
            "device": self.device,
            "gpu": gpu,
            "prosody": self.prosody,
            "reference_sha256": _sha(self.reference.read_bytes()),
        }

    def synth(self, variant: str, text: str) -> tuple[bytes, dict[str, str]]:
        import io

        import soundfile as sf

        wav = self.model.generate(text, audio_prompt_path=str(self.reference), **self.prosody)
        buf = io.BytesIO()
        sf.write(buf, wav.squeeze(0).cpu().numpy(), self.model.sr, format="WAV", subtype="PCM_16")
        return buf.getvalue(), {"x-watermark": "perth (ChatterboxTTS default)"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--engine", choices=["api", "500m"], required=True)
    ap.add_argument("--version", required=True, help="blind-test label, e.g. A")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--variants", nargs="+", default=["en-us", "en-gb"], choices=sorted(VOICE_OF))
    ap.add_argument("--no-accent-arm", action="store_true")
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--preset", default="default")
    ap.add_argument("--revision", default="")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--reference", type=Path, help="500m: clean reference WAV of this variant")
    ap.add_argument("--exaggeration", type=float, default=0.5)
    ap.add_argument("--cfg-weight", type=float, default=0.5)
    ap.add_argument("--retake", default="", help="reason; allows overwriting a first take")
    ap.add_argument("--take", type=int, default=1, help="api: take number (2+ for a retake)")
    ap.add_argument("--only", nargs="+", default=[], help="smoke run: only these ids (01, A-bath)")
    args = ap.parse_args()

    if args.engine == "api":
        if args.retake and args.take < 2:
            raise SystemExit(
                "A retake needs --take 2 or higher (a new generation, not a cache hit)."
            )
        engine: Any = ApiEngine(args.api, args.preset, args.take)
    else:
        if not args.reference or len(args.variants) != 1:
            raise SystemExit("--engine 500m needs --reference and exactly one --variants value.")
        prosody = {"exaggeration": args.exaggeration, "cfg_weight": args.cfg_weight}
        engine = Full500mEngine(args.revision, args.device, args.reference, prosody)
    args.out.mkdir(parents=True, exist_ok=True)
    run_file = args.out / "run.json"
    run: dict[str, Any] = json.loads(run_file.read_text()) if run_file.exists() else {"clips": {}}
    run.update(
        {
            "version": args.version,
            "date_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            **engine.describe(),
        }
    )
    for variant in args.variants:
        for item_id, text in load_items(not args.no_accent_arm):
            if args.only and item_id not in args.only:
                continue
            name = f"{variant}_{item_id}.wav"
            path = args.out / name
            if path.exists() and not args.retake:
                print(f"skip {name} (first take exists)")
                continue
            started = time.monotonic()
            audio, headers = engine.synth(variant, text)
            path.write_bytes(audio)
            run["clips"][name] = {
                "audio_sha256": _sha(audio),
                "seconds_to_generate": round(time.monotonic() - started, 2),
                "watermark": headers.get("x-watermark", ""),
                "take": args.take,
                "retake_reason": args.retake or None,
            }
            print(f"wrote {name}")
            run_file.write_text(json.dumps(run, indent=2))
    run_file.write_text(json.dumps(run, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
