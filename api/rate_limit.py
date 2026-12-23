"""Rate limiting + FIFO synthesis queue (PLAN-v2 §6.4).

- Rate limit: 60 requests/minute per API key (default, tunable via env).
  Sliding window, in-memory. Exceeding it returns 429 with Retry-After.
- Synthesis queue: max 1 concurrent synthesis on a single GPU in v1.
  Extra requests wait FIFO up to ``queue_max`` (default 10); beyond that,
  or after ``request_timeout_s`` waiting (30 s on GPU; 900 s on CPU, where
  one job can run for minutes), the request gets 503 ``engine_busy`` with a
  Retry-After header. Never silent degradation.
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque

from .config import SETTINGS


class RateLimiter:
    """Sliding-window rate limiter, keyed by API-key hash."""

    #: Bound on tracked keys (audit P2): one entry per API key / client IP;
    #: idle keys are swept, so memory cannot grow without limit.
    MAX_KEYS = 10_000

    def __init__(self, per_min: int = 60, window_s: float = 60.0) -> None:
        self.per_min = per_min
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def _sweep(self, now: float) -> None:
        idle = [k for k, h in self._hits.items() if not h or h[-1] <= now - self.window_s]
        for k in idle:
            del self._hits[k]
        if len(self._hits) >= self.MAX_KEYS:  # still full: drop the least recently seen
            oldest = sorted(self._hits, key=lambda k: self._hits[k][-1])
            for k in oldest[: len(self._hits) - self.MAX_KEYS + 1]:
                del self._hits[k]

    def allow(self, key: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        if key not in self._hits and len(self._hits) >= self.MAX_KEYS:
            self._sweep(now)
        hits = self._hits[key]
        while hits and hits[0] <= now - self.window_s:
            hits.popleft()
        if len(hits) >= self.per_min:
            retry_after = int(self.window_s - (now - hits[0])) + 1
            return False, max(1, retry_after)
        hits.append(now)
        return True, 0


class SynthesisQueue:
    """FIFO gate: 1 synthesis at a time, bounded waiters, bounded wait.

    Also records WHAT holds the slot (2026-12-02): on a CPU a single job can
    run for minutes, and "queue is full or timed out" told the owner nothing.
    ``busy_message()`` says which voice is generating and for how long.
    """

    def __init__(self, max_waiters: int = 10, timeout_s: float = 30.0) -> None:
        self._sem = asyncio.Semaphore(1)
        self._waiters = 0
        self.max_waiters = max_waiters
        self.timeout_s = timeout_s
        self._holder: str | None = None
        self._held_since = 0.0

    async def acquire(self, label: str = "") -> bool:
        """True if the slot was acquired, False if the queue is full / timed out."""
        if self._waiters >= self.max_waiters:
            return False
        self._waiters += 1
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=self.timeout_s)
        except TimeoutError:
            return False
        finally:
            self._waiters -= 1
        self._holder = label or "a request"
        self._held_since = time.monotonic()
        return True

    def release(self) -> None:
        # Guard (audit P2): releasing a slot that is not held would raise the
        # semaphore above 1 and silently allow two syntheses at once.
        if self._holder is None:
            return
        self._holder = None
        self._sem.release()

    def snapshot(self) -> dict[str, object]:
        busy = self._holder is not None
        return {
            "busy": busy,
            "running": self._holder if busy else None,
            "running_s": round(time.monotonic() - self._held_since, 1) if busy else 0.0,
            "waiting": self._waiters,
        }

    def busy_message(self) -> str:
        snap = self.snapshot()
        if not snap["busy"]:
            return "The synthesis queue is full. Retry shortly."
        running_s = float(snap["running_s"])  # type: ignore[arg-type]
        minutes, seconds = divmod(int(running_s), 60)
        took = f"{minutes} min {seconds} s" if minutes else f"{seconds} s"
        return (
            f"Busy: still generating {snap['running']} (running for {took}; "
            f"{snap['waiting']} waiting). Waited {self.timeout_s:.0f} s — try again when "
            "it finishes; the same request then comes straight from the cache."
        )


#: Shared singletons (telephony port, Phase 1). The HTTP endpoint
#: (``api/routes/tts.py``) and the telephony WebSocket
#: (``api/telephony_stream.py``) MUST share one synthesis queue — 1
#: concurrent synthesis on a single GPU — and one per-key rate-limit
#: bucket. Two queues would let an HTTP request and a WebSocket stream
#: synthesise at the same time and break the invariant; two rate
#: limiters would give one key 60 req/min on each surface.
RATE_LIMITER = RateLimiter(per_min=SETTINGS.rate_limit_per_min)
#: The ENGLISH slot (Chatterbox). Name kept for compatibility.
SYNTHESIS_QUEUE = SynthesisQueue(
    max_waiters=SETTINGS.queue_max, timeout_s=float(SETTINGS.request_timeout_s)
)
#: The URDU slot (audit P1-7, 2026-12-03). Urdu runs in its own container
#: (OmniVoice), so it gets its own slot: one long Urdu job (RTF ~10 on CPU)
#: used to hold the only slot and make English requests fail with
#: engine_busy. On a CPU host both engines still share the cores — they run
#: side by side more slowly instead of one failing.
URDU_QUEUE = SynthesisQueue(
    max_waiters=SETTINGS.queue_max, timeout_s=float(SETTINGS.request_timeout_s)
)
