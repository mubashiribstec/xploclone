"""XploClone Urdu engine — OmniVoice (k2-fsa) behind a tiny internal HTTP API.

Runs in its own container (Dockerfile.urdu) because OmniVoice needs
transformers>=5.3 and Chatterbox pins an older one. The main API
(api/urdu_client.py) calls it over the private Compose network; no port is
published to the host.

Licences (docs/MODEL-LICENSES.md): code Apache-2.0; model weights CC-BY-NC
(non-commercial — fine for this private, personal-use project, NOT for
commercial or public use); the bundled audio tokenizer is under the Boson
Higgs Audio 2 Community License. Weights are downloaded at runtime into a
Docker volume and never copied into the repo.

Measured 2026-12-02 (CPU, 4 cores with AVX2, num_step 16): 6.3 s of Urdu in
61 s (RTF 9.7), peak RAM 4.2 GB, Whisper CER 0.03, ECAPA similarity 0.72
to a synthetic English reference (control without reference: 0.13).

Endpoints:
- GET  /health      -> {"engine_state": loading|loaded|failed|not_loaded, ...}
- POST /synthesize  {"text", "ref_file", "ref_text", "num_step"?} -> raw
  PCM16 mono (audio/L16) at X-Sample-Rate. ``ref_file`` is a bare file name
  inside the read-only reference mount (no paths, no traversal).
"""

from __future__ import annotations

import hmac
import logging
import os
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

REPO_ID = "k2-fsa/OmniVoice"
# Pinned weights: the exact snapshot measured on 2026-12-02.
REVISION = os.environ.get("XPLOCLONE_URDU_REVISION", "3fc979d1cd72492cd679c5ac2611e0d7ac047ba1")
REF_DIR = Path(os.environ.get("XPLOCLONE_URDU_REF_DIR", "/ref"))
DEFAULT_STEPS = int(os.environ.get("XPLOCLONE_URDU_STEPS", "16"))
THREADS = int(os.environ.get("XPLOCLONE_URDU_THREADS", "0"))
# Shared secret with the API (audit P2, 2026-12-03). The service has no
# published port, but every container on the Compose network (the web UI
# too) could otherwise call /synthesize. Empty = not enforced (older .env
# files); the installers generate one with --urdu.
TOKEN = os.environ.get("XPLOCLONE_URDU_TOKEN", "").strip()
RETRY_DELAYS_S = (15.0, 30.0, 60.0, 120.0, 240.0)
MAX_TEXT_CHARS = 2000

log = logging.getLogger("xploclone.urdu")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


class _State:
    def __init__(self) -> None:
        self.model: Any = None
        self.state = "not_loaded"
        self.error: str | None = None
        self.revision: str | None = None
        self.gen_lock = threading.Lock()  # one generation at a time
        self.prompts: dict[tuple[str, int, int, str], Any] = {}


S = _State()


def _snapshot() -> str:
    from huggingface_hub import snapshot_download

    try:  # cached already: no network at all (VM reboots, rate limits)
        return snapshot_download(REPO_ID, revision=REVISION, local_files_only=True)
    except Exception:  # noqa: BLE001 — not cached yet
        return snapshot_download(REPO_ID, revision=REVISION)


def _load_once() -> None:
    import torch
    from omnivoice import OmniVoice

    if THREADS > 0:
        torch.set_num_threads(THREADS)
    path = _snapshot()
    if Path(path).name != REVISION:
        raise RuntimeError(f"OmniVoice revision mismatch: want {REVISION}, got {Path(path).name}")
    S.model = OmniVoice.from_pretrained(path, device_map="cpu", dtype=torch.float32)
    S.revision = Path(path).name


def load_with_retries() -> None:
    for attempt, delay in enumerate((0.0, *RETRY_DELAYS_S)):
        if delay:
            log.info("load retry %d in %.0f s", attempt, delay)
            time.sleep(delay)
        S.state, S.error = "loading", None
        try:
            started = time.perf_counter()
            _load_once()
            S.state = "loaded"
            log.info("OmniVoice loaded in %.1f s", time.perf_counter() - started)
            return
        except Exception as exc:  # noqa: BLE001 — recorded, retried
            S.state, S.error = "failed", f"{type(exc).__name__}: {exc}"
            log.error("OmniVoice load failed: %s", S.error)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Load in the background: /health answers at once ("loading").
    threading.Thread(target=lambda: load_with_retries(), daemon=True).start()
    yield


app = FastAPI(title="XploClone Urdu engine", docs_url=None, redoc_url=None, lifespan=_lifespan)


@app.get("/health")
def health() -> dict[str, object]:
    return {
        "engine_state": S.state,
        "model": REPO_ID,
        "revision_pinned": REVISION,
        "revision_loaded": S.revision,
        "num_step": DEFAULT_STEPS,
        "sample_rate": getattr(S.model, "sampling_rate", None),
    }


class SynthRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_TEXT_CHARS)
    ref_file: str = Field(..., min_length=1, max_length=128)
    ref_text: str = Field(..., min_length=1, max_length=2000)
    num_step: int | None = Field(None, ge=4, le=64)


def _prompt(ref: Path, ref_text: str) -> Any:
    st = ref.stat()
    key = (ref.name, st.st_mtime_ns, st.st_size, ref_text)
    prompt = S.prompts.get(key)
    if prompt is None:
        # A new clip or transcript replaces the cached prompt for that file.
        S.prompts = {k: v for k, v in S.prompts.items() if k[0] != ref.name}
        prompt = S.model.create_voice_clone_prompt(ref_audio=str(ref), ref_text=ref_text)
        S.prompts[key] = prompt
    return prompt


@app.post("/synthesize")
def synthesize(req: SynthRequest, authorization: str = Header(default="")) -> Response:
    if TOKEN and not hmac.compare_digest(authorization, f"Bearer {TOKEN}"):
        raise HTTPException(401, detail={"code": "unauthorized", "message": "Bad engine token."})
    if S.state != "loaded":
        detail = {"code": "engine_" + S.state, "message": S.error or S.state}
        raise HTTPException(503, detail=detail)
    name = Path(req.ref_file).name
    if name != req.ref_file or not name.endswith(".wav"):
        detail = {"code": "bad_ref", "message": "ref_file must be a file name"}
        raise HTTPException(400, detail=detail)
    ref = REF_DIR / name
    if not ref.is_file():
        raise HTTPException(404, detail={"code": "no_reference", "message": f"{name} not found"})
    with S.gen_lock:
        started = time.perf_counter()
        audio = S.model.generate(
            text=req.text,
            language="ur",
            voice_clone_prompt=_prompt(ref, req.ref_text),
            num_step=req.num_step or DEFAULT_STEPS,
        )[0]
        gen_s = time.perf_counter() - started
    samples = np.clip(np.nan_to_num(np.asarray(audio, dtype=np.float32)), -1.0, 1.0)
    pcm16 = (samples * 32767.0).astype("<i2").tobytes()
    sr = int(S.model.sampling_rate)
    log.info("synthesised %.2f s of audio in %.1f s", len(samples) / sr, gen_s)  # never the text
    return Response(
        content=pcm16,
        media_type=f"audio/L16; rate={sr}",
        headers={"X-Sample-Rate": str(sr), "X-Gen-Seconds": f"{gen_s:.3f}"},
    )
