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
- POST /synthesize  {"text", "ref_file", "ref_text", "num_step"?, "job_id"?} -> raw
  PCM16 mono (audio/L16) at X-Sample-Rate. ``ref_file`` is a bare file name
  inside the read-only reference mount (no paths, no traversal).
- GET  /jobs/{id}         decoding progress of a job (token required)
- POST /jobs/{id}/cancel  stop that job inside the model (token required)
- POST /admin/restart     exit; Docker restarts the container (token required)

Cancel and progress (2026-12-07, owner incident): a generation used to run to
the end even after the API or the browser gave up — 30+ minutes of 100 % CPU
for nobody. Every transformer layer now checks the job's cancel flag
(``cancel_hooks.py``), so a cancel stops the work within about one layer, and
the same hook counts layer calls for real progress. One worker process
(``--workers 1``), one generation at a time (``gen_lock``); waiting jobs can be
cancelled before they start.
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import sys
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

from . import cancel_hooks
from .logfile import JsonFormatter, attach_file_logging, started_at_iso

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
# Safety net if the API that started a job disappears: the service stops a
# generation after this long on its own (the API's watchdog is normally
# much earlier).
MAX_JOB_S = float(os.environ.get("XPLOCLONE_URDU_MAX_JOB_S", "3600"))
WORKERS = 1  # Dockerfile.urdu starts uvicorn with --workers 1; shown on /health
# The decoder layer class whose calls measure decoding progress (one call per
# layer per decoding step). Verified on the pinned OmniVoice, see BUILD-LOG.
PROGRESS_LAYER = os.environ.get("XPLOCLONE_URDU_PROGRESS_LAYER", "Qwen3DecoderLayer")
JOB_ID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")

log = logging.getLogger("xploclone.urdu")
_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(JsonFormatter("urdu"))
log.handlers = [_handler]
log.setLevel(logging.INFO)
log.propagate = False
attach_file_logging(log, "urdu")


def _log(msg: str, level: int = logging.INFO, **fields: object) -> None:
    log.log(level, msg, extra={"fields": fields})


class _Job:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self.cancel = threading.Event()
        self.state = "waiting"  # waiting | generating | done | cancelled | error
        self.calls = 0
        self.expected = 0
        self.started = time.monotonic()
        self.finished: float | None = None

    def public(self) -> dict[str, object]:
        fraction = min(0.99, self.calls / self.expected) if self.expected else 0.0
        if self.state == "done":
            fraction = 1.0
        return {
            "job_id": self.job_id,
            "state": self.state,
            "fraction": round(fraction, 3),
            "layer_calls": self.calls,
            "layer_calls_expected": self.expected,
        }


class _State:
    def __init__(self) -> None:
        self.model: Any = None
        self.state = "not_loaded"
        self.error: str | None = None
        self.revision: str | None = None
        self.gen_lock = threading.Lock()  # one generation at a time
        self.prompts: dict[tuple[str, int, int, str], Any] = {}
        self.started_at = started_at_iso()
        self.loaded_in_s: float | None = None
        self.progress_layers = 0  # decoder layers run per decoding step
        self.hooked = 0
        self.jobs: dict[str, _Job] = {}
        self.jobs_lock = threading.Lock()
        self.current_job: str | None = None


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
    _install_hooks(S.model)


def _install_hooks(model: Any) -> None:
    S.hooked = cancel_hooks.install(cancel_hooks.roots_of(model))
    S.progress_layers = sum(
        1 for _n, m in model.named_modules() if type(m).__name__ == PROGRESS_LAYER
    )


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
            S.loaded_in_s = round(time.perf_counter() - started, 1)
            _log(
                "model loaded",
                engine="omnivoice",
                revision=S.revision,
                seconds=S.loaded_in_s,
                cancel_hooks=S.hooked,
                progress_layers=S.progress_layers,
            )
            return
        except Exception as exc:  # noqa: BLE001 — recorded, retried
            S.state, S.error = "failed", f"{type(exc).__name__}: {exc}"
            _log("model load failed", logging.ERROR, engine="omnivoice", error=S.error)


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
        "workers": WORKERS,
        "started_at": S.started_at,
        "loaded_in_s": S.loaded_in_s,
        "current_job": S.current_job,
        "rss_gb": _rss_gb(),
    }


class SynthRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_TEXT_CHARS)
    ref_file: str = Field(..., min_length=1, max_length=128)
    ref_text: str = Field(..., min_length=1, max_length=2000)
    num_step: int | None = Field(None, ge=4, le=64)
    job_id: str | None = Field(None, max_length=64)


def _rss_gb() -> float | None:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024 / 1024, 2)
    except OSError:
        return None
    return None


def _check_token(authorization: str) -> None:
    if TOKEN and not hmac.compare_digest(authorization, f"Bearer {TOKEN}"):
        raise HTTPException(401, detail={"code": "unauthorized", "message": "Bad engine token."})


def _job(job_id: str) -> _Job:
    """Get or create the job record (a cancel may arrive before the job)."""
    with S.jobs_lock:
        job = S.jobs.get(job_id)
        if job is None:
            job = _Job(job_id)
            S.jobs[job_id] = job
            # Keep the last few finished jobs only.
            done = [j for j in S.jobs.values() if j.finished is not None]
            for old in sorted(done, key=lambda j: j.finished or 0)[:-20]:
                S.jobs.pop(old.job_id, None)
        return job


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
    _check_token(authorization)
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
    if req.job_id is not None and not JOB_ID_RE.match(req.job_id):
        raise HTTPException(400, detail={"code": "bad_job_id", "message": "Bad job id."})
    job = _job(req.job_id or os.urandom(8).hex())
    steps = req.num_step or DEFAULT_STEPS
    safety = threading.Timer(MAX_JOB_S, job.cancel.set)
    safety.daemon = True
    safety.start()
    try:
        with S.gen_lock:
            if job.cancel.is_set():
                job.state, job.finished = "cancelled", time.monotonic()
                _log("job cancelled", job_id=job.job_id, at="before start")
                raise HTTPException(409, detail={"code": "cancelled", "message": "Cancelled."})
            job.state, job.calls = "generating", 0
            job.expected = S.progress_layers * steps
            S.current_job = job.job_id
            _log("job started", job_id=job.job_id, chars=len(req.text), num_step=steps)
            started = time.perf_counter()

            def _count(_module: Any) -> None:
                if type(_module).__name__ == PROGRESS_LAYER:
                    job.calls += 1

            try:
                with cancel_hooks.watching(job.cancel, _count):
                    audio = S.model.generate(
                        text=req.text,
                        language="ur",
                        voice_clone_prompt=_prompt(ref, req.ref_text),
                        num_step=steps,
                    )[0]
            except cancel_hooks.CancelledInModel:
                job.state, job.finished = "cancelled", time.monotonic()
                _log(
                    "job cancelled",
                    job_id=job.job_id,
                    at=f"{job.public()['fraction']:.0%}",
                    seconds=round(time.perf_counter() - started, 1),
                )
                raise HTTPException(
                    409, detail={"code": "cancelled", "message": "Cancelled."}
                ) from None
            except Exception as exc:
                job.state, job.finished = "error", time.monotonic()
                _log("job error", logging.ERROR, job_id=job.job_id, error=type(exc).__name__)
                raise
            finally:
                S.current_job = None
            gen_s = time.perf_counter() - started
    finally:
        safety.cancel()
    samples = np.clip(np.nan_to_num(np.asarray(audio, dtype=np.float32)), -1.0, 1.0)
    pcm16 = (samples * 32767.0).astype("<i2").tobytes()
    sr = int(S.model.sampling_rate)
    audio_s = len(samples) / sr
    job.state, job.finished = "done", time.monotonic()
    _log(  # never the text
        "job done",
        job_id=job.job_id,
        seconds=round(gen_s, 1),
        audio_s=round(audio_s, 2),
        rtf=round(gen_s / audio_s, 2) if audio_s else None,
    )
    return Response(
        content=pcm16,
        media_type=f"audio/L16; rate={sr}",
        headers={"X-Sample-Rate": str(sr), "X-Gen-Seconds": f"{gen_s:.3f}"},
    )


@app.get("/jobs/{job_id}")
def job_status(job_id: str, authorization: str = Header(default="")) -> dict[str, object]:
    _check_token(authorization)
    with S.jobs_lock:
        job = S.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, detail={"code": "no_job", "message": "No such job."})
    return job.public()


@app.post("/jobs/{job_id}/cancel")
def job_cancel(job_id: str, authorization: str = Header(default="")) -> dict[str, object]:
    """Stop a job: inside the model if it runs, at once if it waits, and
    before it starts if its request has not arrived yet."""
    _check_token(authorization)
    if not JOB_ID_RE.match(job_id):
        raise HTTPException(400, detail={"code": "bad_job_id", "message": "Bad job id."})
    job = _job(job_id)
    job.cancel.set()
    if job.state == "waiting" and job.finished is None:
        job.finished = time.monotonic()  # prunable even if it never arrives
    _log("job cancel requested", job_id=job_id, state=job.state)
    return job.public()


@app.post("/admin/restart")
def admin_restart(authorization: str = Header(default="")) -> dict[str, object]:
    """Restart the engine: the process exits and Docker's restart policy
    (unless-stopped) starts the same container again. Replaces killing PIDs
    on the host; no Docker socket is involved."""
    _check_token(authorization)
    _log("restart requested", logging.WARNING)
    threading.Timer(0.5, lambda: os._exit(75)).start()
    return {"restarting": True}
