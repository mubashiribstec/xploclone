"""XploClone optional English engine — Qwen3-TTS 1.7B Base (2026-12-07).

Owner's rule: "install many engines, use one at a time". This service is
OFF unless the installer is run with ``--engines qwen3-tts`` (Compose
profile ``qwen``). It is chosen per job (Generate page "Engine", API field
``engine``); the API never switches to it, or away from it, on its own.

Why a separate container: qwen-tts pins transformers 4.57.3, Chatterbox and
OmniVoice need other versions. Licences: code and weights Apache-2.0
(re-verified at the pinned revision 2026-12-07, not gated). Weights are
downloaded at first use into a Docker volume, never into the repo.

Memory: 1.7B parameters in float32 are ~7 GB before activations. So the
model is NOT loaded at startup. It loads on the first job, only if enough
memory is free (``XPLOCLONE_QWEN_MIN_FREE_GB``; otherwise the job fails with
``not_enough_memory`` and the reason), and it is unloaded after
``XPLOCLONE_QWEN_IDLE_UNLOAD_S`` without jobs, or on request.

Cloning: speaker embedding only (``x_vector_only_mode``). The English voices
keep no transcript of their reference clip, and Qwen's in-context mode needs
the exact words of the clip. Expect lower similarity than in-context mode.

Endpoints (all but /health need the shared token):
- GET  /health                 state, memory, revision
- POST /synthesize             {"text", "ref_file", "job_id"?} -> PCM16 at X-Sample-Rate
- GET  /jobs/{id}              progress (an ESTIMATE: Qwen does not know the length ahead)
- POST /jobs/{id}/cancel       stop inside the model
- POST /load                   load now (the API calls it before a job: "loading" stage)
- POST /admin/unload           free the RAM now
- POST /admin/restart          exit; Docker starts the same container again
"""

from __future__ import annotations

import gc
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

REPO_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
REVISION = os.environ.get("XPLOCLONE_QWEN_REVISION", "fd4b254389122332181a7c3db7f27e918eec64e3")
REF_DIR = Path(os.environ.get("XPLOCLONE_QWEN_REF_DIR", "/ref"))
THREADS = int(os.environ.get("XPLOCLONE_QWEN_THREADS", "0"))
TOKEN = os.environ.get("XPLOCLONE_QWEN_TOKEN", "").strip()
MIN_FREE_GB = float(os.environ.get("XPLOCLONE_QWEN_MIN_FREE_GB", "8"))
IDLE_UNLOAD_S = float(os.environ.get("XPLOCLONE_QWEN_IDLE_UNLOAD_S", "600"))
MAX_JOB_S = float(os.environ.get("XPLOCLONE_QWEN_MAX_JOB_S", "3600"))
DTYPE = os.environ.get("XPLOCLONE_QWEN_DTYPE", "float32")
OUTPUT_SR = 24000  # what the API pipeline expects (api/audio.SAMPLE_RATE)
MAX_TEXT_CHARS = 2000
WORKERS = 1
# One call per talker layer per generated codec frame (12.5 frames per
# second of audio). Progress = calls / (layers x estimated frames).
PROGRESS_LAYER = os.environ.get("XPLOCLONE_QWEN_PROGRESS_LAYER", "Qwen3TTSTalkerDecoderLayer")
FRAMES_PER_CHAR = 0.7  # measured 2026-12-14: 59 chars -> 38 frames (3.0 s)
JOB_ID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")

log = logging.getLogger("xploclone.qwen")
_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(JsonFormatter("qwen"))
log.handlers = [_handler]
log.setLevel(logging.INFO)
log.propagate = False
attach_file_logging(log, "qwen")


def _log(msg: str, level: int = logging.INFO, **fields: object) -> None:
    log.log(level, msg, extra={"fields": fields})


class _Job:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self.cancel = threading.Event()
        self.state = "waiting"  # waiting | loading | generating | done | cancelled | error
        self.calls = 0
        self.expected = 0
        self.finished: float | None = None

    def public(self) -> dict[str, object]:
        # An estimate: never shows more than 95 % before the end.
        fraction = min(0.95, self.calls / self.expected) if self.expected else 0.0
        if self.state == "done":
            fraction = 1.0
        return {
            "job_id": self.job_id,
            "state": self.state,
            "fraction": round(fraction, 3),
            "estimated": True,
            "layer_calls": self.calls,
            "layer_calls_expected": self.expected,
        }


class _State:
    def __init__(self) -> None:
        self.model: Any = None
        self.state = "not_loaded"  # not_loaded | loading | loaded | failed
        self.error: str | None = None
        self.revision: str | None = None
        self.gen_lock = threading.Lock()
        self.load_lock = threading.Lock()
        self.prompts: dict[tuple[str, int, int], Any] = {}
        self.started_at = started_at_iso()
        self.loaded_in_s: float | None = None
        self.last_used = time.monotonic()
        self.progress_layers = 0
        self.hooked = 0
        self.jobs: dict[str, _Job] = {}
        self.jobs_lock = threading.Lock()
        self.current_job: str | None = None
        self.base_rss_gb = 0.0  # this process before any model (set at startup)


S = _State()


def _read_int(path: str) -> int | None:
    try:
        raw = Path(path).read_text().strip()
    except OSError:
        return None
    return None if raw == "max" else int(raw)


def _stat(path: str, key: str) -> int:
    try:
        for line in Path(path).read_text().splitlines():
            name, _, value = line.partition(" ")
            if name == key:
                return int(value)
    except (OSError, ValueError):
        pass
    return 0


def _cgroup_room_gb() -> float | None:
    """Room left under the container's memory limit, not counting the page
    cache the kernel can drop (inactive files — e.g. the 4.3 GB of weights
    just read; Docker's own "usage" does the same). cgroup v2, then v1."""
    v2, v1 = "/sys/fs/cgroup/", "/sys/fs/cgroup/memory/"
    for limit_p, used_p, stat_p, key in (
        (v2 + "memory.max", v2 + "memory.current", v2 + "memory.stat", "inactive_file"),
        (
            v1 + "memory.limit_in_bytes",
            v1 + "memory.usage_in_bytes",
            v1 + "memory.stat",
            "total_inactive_file",
        ),
    ):
        limit, used = _read_int(limit_p), _read_int(used_p)
        if limit is None or used is None or limit >= 1 << 60:  # unlimited
            continue
        return (limit - max(0, used - _stat(stat_p, key))) / 1024**3
    return None


def free_gb() -> float | None:
    """Memory this container can still use: the smaller of the host's
    MemAvailable and the room left under the container's memory limit."""
    avail: float | None = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                avail = int(line.split()[1]) / 1024 / 1024
    except OSError:
        pass
    room = _cgroup_room_gb()
    if room is not None:
        avail = room if avail is None else min(avail, room)
    return None if avail is None else round(avail, 2)


def _reusable_gb() -> float:
    """Memory this process still holds from an unloaded model: freed by
    Python, not yet returned to the system, and reused by the next load
    (measured 2026-12-14: 3.0 GB held after an unload)."""
    rss = _rss_gb()
    return max(0.0, (rss or 0.0) - S.base_rss_gb) if S.base_rss_gb else 0.0


def _trim() -> None:
    """Give freed heap back to the system (glibc), so the host sees it free."""
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def _rss_gb() -> float | None:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024 / 1024, 2)
    except OSError:
        return None
    return None


def _snapshot() -> str:
    from huggingface_hub import snapshot_download

    try:
        return snapshot_download(REPO_ID, revision=REVISION, local_files_only=True)
    except Exception:  # noqa: BLE001 — not cached yet
        return snapshot_download(REPO_ID, revision=REVISION)


def _load_model() -> Any:
    import torch
    from qwen_tts import Qwen3TTSModel

    if THREADS > 0:
        torch.set_num_threads(THREADS)
    path = _snapshot()
    if Path(path).name != REVISION:
        raise RuntimeError(f"Qwen3-TTS revision mismatch: want {REVISION}, got {Path(path).name}")
    dtype = torch.bfloat16 if DTYPE == "bfloat16" else torch.float32
    model = Qwen3TTSModel.from_pretrained(path, device_map="cpu", dtype=dtype)
    S.revision = Path(path).name
    return model


class NotEnoughMemory(RuntimeError):
    pass


def ensure_loaded(job: _Job | None = None) -> None:
    """Load on first use. Refuses (never swaps the host to death) when too
    little memory is free."""
    with S.load_lock:
        if S.state == "loaded" and S.model is not None:
            return
        free = free_gb()
        if free is not None:
            free = round(free + _reusable_gb(), 2)
        if free is not None and free < MIN_FREE_GB:
            S.state, S.error = "not_loaded", f"only {free} GB free, needs {MIN_FREE_GB} GB"
            _log("load refused", logging.WARNING, engine="qwen3-tts", free_gb=free)
            raise NotEnoughMemory(S.error)
        if job is not None:
            job.state = "loading"
        S.state, S.error = "loading", None
        started = time.perf_counter()
        try:
            model = _load_model()
        except Exception as exc:
            S.state, S.error = "failed", f"{type(exc).__name__}: {exc}"
            _log("model load failed", logging.ERROR, engine="qwen3-tts", error=S.error)
            raise
        S.model = model
        S.hooked = cancel_hooks.install(cancel_hooks.roots_of(model.model))
        S.progress_layers = sum(
            1 for _n, m in model.model.named_modules() if type(m).__name__ == PROGRESS_LAYER
        )
        S.loaded_in_s = round(time.perf_counter() - started, 1)
        S.state = "loaded"
        S.last_used = time.monotonic()
        _log(
            "model loaded",
            engine="qwen3-tts",
            revision=S.revision,
            seconds=S.loaded_in_s,
            cancel_hooks=S.hooked,
            progress_layers=S.progress_layers,
            rss_gb=_rss_gb(),
        )


def unload(reason: str) -> bool:
    with S.gen_lock, S.load_lock:
        if S.model is None:
            return False
        S.model = None
        S.prompts = {}
        S.state = "not_loaded"
        gc.collect()
        _trim()
        _log("model unloaded", engine="qwen3-tts", reason=reason, rss_gb=_rss_gb())
        return True


def _idle_loop() -> None:
    while True:
        time.sleep(30)
        if (
            IDLE_UNLOAD_S > 0
            and S.model is not None
            and S.current_job is None
            and time.monotonic() - S.last_used > IDLE_UNLOAD_S
        ):
            unload(f"idle {IDLE_UNLOAD_S:.0f} s")


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    S.base_rss_gb = _rss_gb() or 0.0
    threading.Thread(target=_idle_loop, daemon=True).start()
    _log("started", engine="qwen3-tts", free_gb=free_gb(), min_free_gb=MIN_FREE_GB)
    yield


app = FastAPI(title="XploClone Qwen3-TTS engine", docs_url=None, redoc_url=None, lifespan=_lifespan)


@app.get("/health")
def health() -> dict[str, object]:
    # Lazy engine: "not_loaded" is a healthy, ready-to-load state.
    return {
        "engine_state": S.state,
        "error": S.error,
        "model": REPO_ID,
        "revision_pinned": REVISION,
        "revision_loaded": S.revision if S.model is not None else None,
        "lazy": True,
        "idle_unload_s": IDLE_UNLOAD_S,
        "min_free_gb": MIN_FREE_GB,
        "free_gb": free_gb(),
        "workers": WORKERS,
        "started_at": S.started_at,
        "loaded_in_s": S.loaded_in_s,
        "current_job": S.current_job,
        "rss_gb": _rss_gb(),
        "dtype": DTYPE,
    }


class SynthRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_TEXT_CHARS)
    ref_file: str = Field(..., min_length=1, max_length=128)
    job_id: str | None = Field(None, max_length=64)


def _check_token(authorization: str) -> None:
    if TOKEN and not hmac.compare_digest(authorization, f"Bearer {TOKEN}"):
        raise HTTPException(401, detail={"code": "unauthorized", "message": "Bad engine token."})


def _job(job_id: str) -> _Job:
    with S.jobs_lock:
        job = S.jobs.get(job_id)
        if job is None:
            job = _Job(job_id)
            S.jobs[job_id] = job
            done = [j for j in S.jobs.values() if j.finished is not None]
            for old in sorted(done, key=lambda j: j.finished or 0)[:-20]:
                S.jobs.pop(old.job_id, None)
        return job


def _prompt(ref: Path) -> Any:
    st = ref.stat()
    key = (ref.name, st.st_mtime_ns, st.st_size)
    prompt = S.prompts.get(key)
    if prompt is None:
        S.prompts = {k: v for k, v in S.prompts.items() if k[0] != ref.name}
        prompt = S.model.create_voice_clone_prompt(ref_audio=str(ref), x_vector_only_mode=True)
        S.prompts[key] = prompt
    return prompt


def _cancelled(job: _Job, at: str) -> HTTPException:
    job.state, job.finished = "cancelled", time.monotonic()
    _log("job cancelled", job_id=job.job_id, at=at)
    return HTTPException(409, detail={"code": "cancelled", "message": "Cancelled."})


@app.post("/synthesize")
def synthesize(req: SynthRequest, authorization: str = Header(default="")) -> Response:
    _check_token(authorization)
    name = Path(req.ref_file).name
    if name != req.ref_file or not name.endswith(".wav"):
        raise HTTPException(400, detail={"code": "bad_ref", "message": "ref_file must be a name"})
    ref = REF_DIR / name
    if not ref.is_file():
        raise HTTPException(404, detail={"code": "no_reference", "message": f"{name} not found"})
    if req.job_id is not None and not JOB_ID_RE.match(req.job_id):
        raise HTTPException(400, detail={"code": "bad_job_id", "message": "Bad job id."})
    job = _job(req.job_id or os.urandom(8).hex())
    safety = threading.Timer(MAX_JOB_S, job.cancel.set)
    safety.daemon = True
    safety.start()
    try:
        with S.gen_lock:
            if job.cancel.is_set():
                raise _cancelled(job, "before start")
            S.current_job = job.job_id
            try:
                ensure_loaded(job)
            except NotEnoughMemory as exc:
                job.state, job.finished = "error", time.monotonic()
                raise HTTPException(
                    503, detail={"code": "not_enough_memory", "message": str(exc)}
                ) from None
            except Exception:
                job.state, job.finished = "error", time.monotonic()
                raise HTTPException(
                    503, detail={"code": "engine_failed", "message": S.error or "load failed"}
                ) from None
            finally:
                S.current_job = None
            if job.cancel.is_set():
                raise _cancelled(job, "after load")
            frames = max(12, int(len(req.text) * FRAMES_PER_CHAR))
            job.state, job.calls = "generating", 0
            job.expected = S.progress_layers * frames
            S.current_job = job.job_id
            _log("job started", job_id=job.job_id, chars=len(req.text))
            started = time.perf_counter()

            def _count(module: Any) -> None:
                if type(module).__name__ == PROGRESS_LAYER:
                    job.calls += 1

            try:
                with cancel_hooks.watching(job.cancel, _count):
                    wavs, sr = S.model.generate_voice_clone(
                        text=req.text,
                        language="English",
                        voice_clone_prompt=_prompt(ref),
                        # A runaway guard: ~4x the expected length.
                        max_new_tokens=min(2048, frames * 4 + 48),
                    )
            except cancel_hooks.CancelledInModel:
                raise _cancelled(job, f"{job.public()['fraction']:.0%}") from None
            except Exception as exc:
                job.state, job.finished = "error", time.monotonic()
                _log("job error", logging.ERROR, job_id=job.job_id, error=type(exc).__name__)
                raise
            finally:
                S.current_job = None
                S.last_used = time.monotonic()
            gen_s = time.perf_counter() - started
    finally:
        safety.cancel()
    audio = np.asarray(wavs[0], dtype=np.float32)
    if int(sr) != OUTPUT_SR:
        import librosa

        audio = librosa.resample(audio, orig_sr=int(sr), target_sr=OUTPUT_SR)
    samples = np.clip(np.nan_to_num(audio), -1.0, 1.0)
    pcm16 = (samples * 32767.0).astype("<i2").tobytes()
    audio_s = len(samples) / OUTPUT_SR
    job.state, job.finished = "done", time.monotonic()
    _log(
        "job done",
        job_id=job.job_id,
        seconds=round(gen_s, 1),
        audio_s=round(audio_s, 2),
        rtf=round(gen_s / audio_s, 2) if audio_s else None,
        frames_est=frames,
        layer_calls=job.calls,
    )
    return Response(
        content=pcm16,
        media_type=f"audio/L16; rate={OUTPUT_SR}",
        headers={"X-Sample-Rate": str(OUTPUT_SR), "X-Gen-Seconds": f"{gen_s:.3f}"},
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
    _check_token(authorization)
    if not JOB_ID_RE.match(job_id):
        raise HTTPException(400, detail={"code": "bad_job_id", "message": "Bad job id."})
    job = _job(job_id)
    job.cancel.set()
    if job.state == "waiting" and job.finished is None:
        job.finished = time.monotonic()  # prunable even if it never arrives
    _log("job cancel requested", job_id=job_id, state=job.state)
    return job.public()


@app.post("/load")
def load(authorization: str = Header(default="")) -> dict[str, object]:
    """Load the model now (the API calls this before a Qwen job, so the job
    shows "loading" — not decoding time — while it downloads / loads)."""
    _check_token(authorization)
    try:
        ensure_loaded()
    except NotEnoughMemory as exc:
        raise HTTPException(
            503, detail={"code": "not_enough_memory", "message": str(exc)}
        ) from None
    except Exception:
        raise HTTPException(
            503, detail={"code": "engine_failed", "message": S.error or "load failed"}
        ) from None
    S.last_used = time.monotonic()
    return {"engine_state": S.state, "loaded_in_s": S.loaded_in_s}


@app.post("/admin/unload")
def admin_unload(authorization: str = Header(default="")) -> dict[str, object]:
    _check_token(authorization)
    return {"unloaded": unload("requested"), "rss_gb": _rss_gb()}


@app.post("/admin/restart")
def admin_restart(authorization: str = Header(default="")) -> dict[str, object]:
    _check_token(authorization)
    _log("restart requested", logging.WARNING)
    threading.Timer(0.5, lambda: os._exit(75)).start()
    return {"restarting": True}
