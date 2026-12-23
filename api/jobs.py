"""Generation jobs: id, stage, real progress, ETA, cancel, watchdog (2026-12-07).

Why (owner incident, 7 Dec): a 75-character Urdu sentence ran for 19+ minutes
with no progress, no Stop, and kept the CPU at 100 % for 30+ minutes after the
portal gave up. A job here is what the portal shows and cancels:

- ``job_id``: chosen by the client (the portal sends a UUID) so it can poll and
  cancel before the response arrives; generated here if missing.
- Stages: ``queued -> loading -> generating -> encoding -> done`` or ``error`` /
  ``cancelled``. A failed or cancelled job keeps its last REAL progress.
- Progress: finished sentences (by characters) plus, inside a sentence, the
  engine's own decoding progress when it reports one (OmniVoice: decoder
  layer calls; ``api/cancel_hooks.py``). Never derived from a timer.
- ETA: seconds per character measured on THIS host per engine (moving
  average); "estimating" until one sentence of that engine has finished.
- Cancel: a ``threading.Event`` per job. The engine checks it between
  sentences AND inside the model call (``api/cancel_hooks.py``), so the CPU is
  freed within about one decoder layer, not after the sentence.
- Watchdog: per-sentence timeout scaled by length and measured speed, plus a
  whole-job cap (``api/config.py``). On timeout the job is cancelled with
  reason ``timeout`` and reported as an error.
- Nobody watching: a portal job that is not polled for ``watch_timeout_s`` is
  cancelled (closed tab). A reload keeps polling the same id, so it resumes.

In memory only: a restart of the API ends every job (the portal then says so).
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .config import SETTINGS

STAGES = ("queued", "loading", "generating", "encoding", "done", "error", "cancelled")
FINAL = {"done", "error", "cancelled"}
MAX_JOBS = 200
KEEP_FINISHED_S = 3600.0
MAX_AUDIO_KEPT = 6  # finished jobs whose audio is kept for a resumed page
JOB_ID_CHARS = set("0123456789abcdefABCDEF-")


def valid_job_id(job_id: str) -> bool:
    return 8 <= len(job_id) <= 64 and set(job_id) <= JOB_ID_CHARS


@dataclass
class Job:
    job_id: str
    owner: str
    voice_id: str
    engine: str
    chars: int
    sentence_chars: list[int]
    created: float = field(default_factory=time.time)
    stage: str = "queued"
    sentences_done: int = 0
    inner_fraction: float = 0.0  # progress inside the current sentence, 0..1
    inner_detail: str = ""
    queue_position: int | None = None
    queue_holder: str | None = None
    generating_since: float | None = None
    run_since: float | None = None  # left the queue (loading or generating)
    sentence_started: float | None = None
    finished: float | None = None
    error_code: str | None = None
    error: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    cancel_reason: str | None = None
    last_seen: float = field(default_factory=time.monotonic)
    watched: bool = False  # True for portal jobs (polled); False = plain API call
    library_id: str | None = None
    audio_s: float = 0.0
    audio: bytes | None = None  # finished WAV, for a page that reloaded
    pcm: bytes | None = None  # result for the waiting HTTP response (then cleared)
    eta_initial_s: float | None = None

    # ── derived ──────────────────────────────────────────────────────────
    @property
    def sentences(self) -> int:
        return len(self.sentence_chars)

    def done_chars(self) -> float:
        done: float = sum(self.sentence_chars[: self.sentences_done])
        if self.sentences_done < self.sentences:
            done += self.inner_fraction * self.sentence_chars[self.sentences_done]
        return float(done)

    def percent(self) -> float:
        if self.stage == "done":
            return 100.0
        if not self.chars:
            return 0.0
        # A job that failed keeps its last real value; never jumps to 100.
        return round(min(99.0, 100.0 * self.done_chars() / self.chars), 1)

    def public(self, speed: SpeedModel) -> dict[str, Any]:
        now = time.time()
        eta = speed.eta_s(self) if self.stage in ("queued", "loading", "generating") else None
        elapsed = (self.finished or now) - self.created
        return {
            "job_id": self.job_id,
            "voice_id": self.voice_id,
            "engine": self.engine,
            "stage": self.stage,
            "chars": self.chars,
            "sentences": self.sentences,
            "sentence": min(self.sentences, self.sentences_done + 1)
            if self.stage == "generating"
            else self.sentences_done,
            "sentences_done": self.sentences_done,
            "inner": {"fraction": round(self.inner_fraction, 3), "detail": self.inner_detail},
            "percent": self.percent(),
            "eta_s": None if eta is None else round(eta, 1),
            "eta_initial_s": None if self.eta_initial_s is None else round(self.eta_initial_s, 1),
            "estimating": self.stage == "generating" and eta is None,
            "elapsed_s": round(elapsed, 1),
            "queue": {"position": self.queue_position, "holder": self.queue_holder},
            "error": None
            if self.error_code is None
            else {"code": self.error_code, "message": self.error},
            "cancel_reason": self.cancel_reason,
            "library_id": self.library_id,
            "audio_s": round(self.audio_s, 2),
            "audio_ready": self.audio is not None,
        }


class SpeedModel:
    """Measured seconds per character, per engine, on this host (EMA)."""

    def __init__(self, alpha: float = 0.4) -> None:
        self.alpha = alpha
        self._s_per_char: dict[str, float] = {}
        self._lock = threading.Lock()

    def observe(self, engine: str, seconds: float, chars: int) -> None:
        if chars <= 0 or seconds <= 0:
            return
        value = seconds / chars
        with self._lock:
            old = self._s_per_char.get(engine)
            self._s_per_char[engine] = (
                value if old is None else (1 - self.alpha) * old + self.alpha * value
            )

    def s_per_char(self, engine: str) -> float | None:
        with self._lock:
            return self._s_per_char.get(engine)

    def snapshot(self) -> dict[str, float]:
        with self._lock:
            return {k: round(v, 3) for k, v in self._s_per_char.items()}

    def eta_s(self, job: Job) -> float | None:
        rate = self.s_per_char(job.engine)
        if rate is None:
            return None
        remaining = max(0.0, job.chars - job.done_chars())
        return remaining * rate

    def sentence_timeout_s(self, engine: str, chars: int) -> float:
        """Per-sentence watchdog: never below the base; scaled by length and
        by this host's measured speed (4x margin), or the configured per-char
        default before anything was measured."""
        rate = self.s_per_char(engine)
        per_char = SETTINGS.sentence_timeout_per_char_s if rate is None else 4.0 * rate
        return max(float(SETTINGS.sentence_timeout_s), per_char * max(1, chars))


class JobExists(ValueError):
    """This job id was used before; ``job`` is what became of it."""

    def __init__(self, job: Job) -> None:
        super().__init__("job_id already used")
        self.job = job


class JobStore:
    def job_timeout_s(self, job: Job) -> float:
        """Whole-job cap, counted from when the job LEFT the queue (waiting has
        its own limit). Never below the configured cap; once this host's
        speed is known, at least 3x what the whole text should take — a long
        Urdu text running at normal speed is not a timeout (audit 2026-12-14)."""
        rate = self.speed.s_per_char(job.engine)
        expected = 0.0 if rate is None else 3.0 * rate * job.chars
        return max(float(SETTINGS.job_timeout_s), expected)

    def __init__(self) -> None:
        # Called (best effort) for every cancel; main.py forwards Urdu
        # cancels to the Urdu service.
        self.on_cancel: Callable[[Job], None] | None = None
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._lock = threading.Lock()
        self.speed = SpeedModel()
        self._watchdog: threading.Thread | None = None
        self._stop = threading.Event()

    # ── lifecycle ────────────────────────────────────────────────────────
    def create(
        self,
        job_id: str | None,
        owner: str,
        voice_id: str,
        engine: str,
        sentence_chars: list[int],
        watched: bool,
    ) -> Job:
        jid = job_id if job_id and valid_job_id(job_id) else uuid.uuid4().hex
        job = Job(
            job_id=jid,
            owner=owner,
            voice_id=voice_id,
            engine=engine,
            chars=sum(sentence_chars),
            sentence_chars=list(sentence_chars) or [0],
            watched=watched,
        )
        job.eta_initial_s = self.speed.eta_s(job)
        with self._lock:
            old = self._jobs.get(jid)
            if old is not None:
                # One id is one job, also after it ended. A browser quietly
                # sends a request again when the connection breaks before the
                # first byte; that used to START A CANCELLED JOB OVER (found
                # 2026-12-23: Cancel during a streamed first sentence).
                raise JobExists(old)
            self._jobs[jid] = job
            self._jobs.move_to_end(jid)
            self._prune_locked()
        self._ensure_watchdog()
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def touch(self, job: Job) -> None:
        job.last_seen = time.monotonic()

    def list_running(self) -> list[Job]:
        with self._lock:
            return [j for j in self._jobs.values() if j.stage not in FINAL]

    def _prune_locked(self) -> None:
        now = time.time()
        for jid in list(self._jobs):
            j = self._jobs[jid]
            if j.stage in FINAL and j.finished and now - j.finished > KEEP_FINISHED_S:
                del self._jobs[jid]
        while len(self._jobs) > MAX_JOBS:
            jid, j = next(iter(self._jobs.items()))
            if j.stage not in FINAL:
                break
            del self._jobs[jid]
        kept = [j for j in reversed(self._jobs.values()) if j.audio is not None]
        for j in kept[MAX_AUDIO_KEPT:]:
            j.audio = None

    # ── state changes (called from the request handler / worker thread) ──
    def set_stage(self, job: Job, stage: str) -> None:
        assert stage in STAGES
        job.stage = stage
        if stage in ("loading", "generating") and job.run_since is None:
            job.run_since = time.time()
        if stage == "generating" and job.generating_since is None:
            job.generating_since = time.time()
            job.sentence_started = time.monotonic()
        if stage in FINAL:
            job.finished = time.time()
            with self._lock:
                self._prune_locked()

    def sentence_done(self, job: Job, seconds: float, chars: int, audio_s: float) -> None:
        self.speed.observe(job.engine, seconds, chars)
        job.sentences_done += 1
        job.inner_fraction = 0.0
        job.inner_detail = ""
        job.audio_s += audio_s
        job.sentence_started = time.monotonic()

    def request_cancel(self, job: Job, reason: str) -> bool:
        if job.stage in FINAL:
            return False
        if job.cancel_reason is None:
            job.cancel_reason = reason
        job.cancel.set()
        if self.on_cancel is not None:
            try:
                self.on_cancel(job)
            except Exception:  # noqa: BLE001 — cancelling must not raise
                pass
        return True

    def fail(self, job: Job, code: str, message: str) -> None:
        job.error_code, job.error = code, message
        self.set_stage(job, "error")

    # ── watchdog ─────────────────────────────────────────────────────────
    def _ensure_watchdog(self) -> None:
        if self._watchdog is not None and self._watchdog.is_alive():
            return
        self._watchdog = threading.Thread(target=self._watch, name="job-watchdog", daemon=True)
        self._watchdog.start()

    def check_once(self, now_mono: float | None = None) -> list[tuple[str, str]]:
        """One watchdog pass. Returns (job_id, reason) for jobs it cancelled."""
        now = time.monotonic() if now_mono is None else now_mono
        acted = []
        for job in self.list_running():
            if job.cancel.is_set():
                continue
            reason = None
            if job.watched and now - job.last_seen > SETTINGS.job_watch_timeout_s:
                reason = "nobody_watching"
            elif job.stage == "generating" and job.sentence_started is not None:
                idx = min(job.sentences_done, job.sentences - 1)
                limit = self.speed.sentence_timeout_s(job.engine, job.sentence_chars[idx])
                if now - job.sentence_started > limit:
                    reason = "sentence_timeout"
            if (
                reason is None
                and job.run_since is not None
                and time.time() - job.run_since > self.job_timeout_s(job)
            ):
                reason = "job_timeout"
            if reason is not None and self.request_cancel(job, reason):
                acted.append((job.job_id, reason))
        return acted

    def _watch(self) -> None:
        from .logging_config import logger

        while not self._stop.wait(2.0):
            for job_id, reason in self.check_once():
                logger.warning(
                    "job watchdog", extra={"fields": {"job_id": job_id, "reason": reason}}
                )


JOBS = JobStore()

# Plain-language reasons for the portal.
CANCEL_MESSAGES = {
    "user": "Cancelled.",
    "client_gone": "The page that started it went away.",
    "nobody_watching": "Nobody was watching this job any more (page closed), so it was stopped.",
    "sentence_timeout": "A sentence took far longer than this computer normally needs — stopped.",
    "voice_deleted": "The voice was deleted, so its generation was stopped.",
    "job_timeout": "The job hit the overall time limit — stopped.",
}
