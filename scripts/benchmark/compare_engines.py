"""Same text, same voice, several engines — one after the other (2026-12-07).

Calls the running API (POST /v1/tts with ``engine``), writes one WAV per
engine and ``compare.json`` with what each engine took. It never runs two
engines at once (the server would queue them anyway) and it RANKS NOTHING:
listen to the files, or use the blind test (docs/BENCHMARK-500M-BLIND-TEST.md).

    python scripts/benchmark/compare_engines.py --api http://127.0.0.1:8000 \\
        --key "$XPLOCLONE_API_KEY" --voice mubashir-en-us \\
        --engines chatterbox-nano,qwen3-tts-1.7b --out outputs/compare

An engine that fails is reported as failed with its reason; the script does
not try another engine in its place.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

DEFAULT_TEXT = (
    "Thank you for calling. I have your order in front of me, and it will arrive on Tuesday."
)


def run_one(
    client: httpx.Client, api: str, voice: str, text: str, engine: str
) -> dict[str, object]:
    started = time.perf_counter()
    try:
        r = client.post(
            f"{api}/v1/tts",
            json={"voice_id": voice, "text": text, "engine": engine, "format": "wav"},
        )
    except httpx.HTTPError as exc:
        return {"engine": engine, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    seconds = round(time.perf_counter() - started, 2)
    if r.status_code != 200:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text[:200]
        return {"engine": engine, "ok": False, "status": r.status_code, "error": detail}
    return {
        "engine": engine,
        "ok": True,
        "seconds": seconds,
        "engine_header": r.headers.get("X-XploClone-Engine"),
        "watermark": r.headers.get("X-Watermark"),
        "cache": r.headers.get("X-Cache"),
        "bytes": len(r.content),
        "_audio": r.content,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--key", required=True, help="API key (Bearer)")
    ap.add_argument("--voice", required=True)
    ap.add_argument("--engines", required=True, help="comma-separated engine ids")
    ap.add_argument("--text", default=DEFAULT_TEXT)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--timeout", type=float, default=1800.0)
    args = ap.parse_args()

    engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    if len(engines) < 2:
        print("Give at least two engines to compare.", file=sys.stderr)
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    headers = {"Authorization": f"Bearer {args.key}"}
    results = []
    with httpx.Client(headers=headers, timeout=args.timeout, trust_env=False) as client:
        for engine in engines:  # one after the other, never in parallel
            res = run_one(client, args.api.rstrip("/"), args.voice, args.text, engine)
            audio = res.pop("_audio", None)
            if isinstance(audio, bytes):
                path = args.out / f"{args.voice}--{engine}.wav"
                path.write_bytes(audio)
                res["file"] = str(path)
            results.append(res)
            print(json.dumps(res))
    report = {
        "when": datetime.now(UTC).isoformat(timespec="seconds"),
        "voice": args.voice,
        "chars": len(args.text),
        "results": results,
        "note": "Timings from one run on this host. Ranks nothing; listen or blind-test.",
    }
    (args.out / "compare.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if all(r.get("ok") for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
