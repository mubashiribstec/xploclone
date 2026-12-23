"""Configuration for the XploClone API.

All settings come from the environment. No secrets are hard-coded.
The only API key material in this service is a SHA-256 *hash* of the admin
key (``XPLOCLONE_API_KEY_HASH``); the plaintext key is never stored here.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

NANO_REVISION_PIN = "71ccd1d0081b430592cea481f4307e764e07bc64"
TURBO_REVISION_PIN = "749d1c1a46eb10492095d68fbcf55691ccf137cd"


def _pinned_env(name: str, pin: str) -> str:
    """A model revision from the environment, or the pin when unset OR empty.

    Audit P1-2: Compose's env_file turns ``NAME=`` into "", and
    ``os.environ.get(name, pin)`` then returned "" — which downloaded the
    model repo's moving default branch instead of the pinned snapshot.
    """
    return os.environ.get(name, "").strip() or pin


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


_CPU = os.environ.get("XPLOCLONE_DEVICE", "cuda") == "cpu"


@dataclass(frozen=True)
class Settings:
    """Runtime settings, read once at startup."""

    api_key_hash: str = os.environ.get("XPLOCLONE_API_KEY_HASH", "")
    device: str = os.environ.get("XPLOCLONE_DEVICE", "cuda")
    # Engine: "turbo" (350M, GPU prod) or "nano" (110M, CPU test mode).
    # Nano is the same ChatterboxTurboTTS class with nano=True
    # (ResembleAI/chatterbox-nano, MIT, 10 s reference clip, vendor claim
    # 3x real-time on 8 CPU cores — unmeasured here, see
    # docs/OPEN-SOURCE-CLONERS-2026.md). Default turbo; CPU mode
    # (install.sh --cpu / docker-compose.cpu.yml) sets nano.
    engine: str = os.environ.get("XPLOCLONE_ENGINE", "turbo").lower()
    # Hugging Face revision pinned for the Nano weights. Pinned
    # 2026-10-31 to the snapshot commit actually downloaded and
    # tested on CPU/Nano (71ccd1d0081b430592cea481f4307e764e07bc64) —
    # the Nano weights must match the git-master chatterbox code
    # (see pyproject.toml). Turbo's revision is pinned by default
    # and must never be left empty.
    chatterbox_nano_revision: str = _pinned_env(
        "XPLOCLONE_CHATTERBOX_NANO_REVISION", NANO_REVISION_PIN
    )
    # Torch threads on CPU (0 = torch default, usually #cores). Set to 8
    # for Nano's vendor-claimed 3x real-time (8 threads).
    torch_threads: int = _int_env("XPLOCLONE_TORCH_THREADS", 0)
    # Per-sentence HTTP streaming for pcm16 (1 = on). WAV stays whole-file
    # (its header needs the total size up front); see api/routes/tts.py.
    stream_per_sentence: bool = os.environ.get("XPLOCLONE_STREAM_PER_SENTENCE", "1") == "1"
    # Identical-request audio cache (in-memory, per process). 0 disables.
    cache_ttl_s: int = _int_env("XPLOCLONE_AUDIO_CACHE_TTL_S", 3600)
    cache_max_entries: int = _int_env("XPLOCLONE_AUDIO_CACHE_MAX_ENTRIES", 32)
    ref_dir: str = os.environ.get("XPLOCLONE_REF_DIR", "api/reference")
    chatterbox_revision: str = _pinned_env("XPLOCLONE_CHATTERBOX_REVISION", TURBO_REVISION_PIN)
    rate_limit_per_min: int = _int_env("XPLOCLONE_RATE_LIMIT_PER_MIN", 60)
    queue_max: int = _int_env("XPLOCLONE_QUEUE_MAX", 10)
    # How long a request waits for the synthesis slot. 30 s on GPU; on CPU a
    # single job runs for minutes, so the default is 15 min there whether or
    # not docker-compose.cpu.yml is used (audit P2: the long wait used to
    # exist only on the Compose path).
    request_timeout_s: int = _int_env(
        "XPLOCLONE_REQUEST_TIMEOUT_S",
        900 if _CPU else 30,
    )
    max_chars: int = _int_env("XPLOCLONE_MAX_CHARS", 5000)
    # Hosts allowed by TrustedHostMiddleware (m17). Same-origin via the
    # Next.js proxy only; direct browser calls are not supported.
    # "testserver" is added by tests/conftest.py for TestClient.
    allowed_hosts: tuple[str, ...] = tuple(
        h.strip()
        for h in os.environ.get("XPLOCLONE_ALLOWED_HOSTS", "localhost,127.0.0.1,api,web").split(",")
        if h.strip()
    )
    # Startup warmup (m7): load the English engine at startup so /health
    # reports readiness and the first request does not pay the full
    # model-load time. Off by default — CPU-only smoke tests start fast.
    warmup_on_startup: bool = os.environ.get("XPLOCLONE_WARMUP_ON_STARTUP", "0") == "1"
    # If 1 (and warmup is on, and a reference clip exists), also run one
    # short generation at startup to warm the generation path. Off by
    # default; the first real request still works without it.
    warmup_generate: bool = os.environ.get("XPLOCLONE_WARMUP_GENERATE", "0") == "1"
    # When 1, the API starts without an API key hash (local dev only).
    # Production must always set XPLOCLONE_API_KEY_HASH.
    allow_no_auth: bool = os.environ.get("XPLOCLONE_ALLOW_NO_AUTH", "0") == "1"
    # Urdu engine (OmniVoice container, docker-compose profile "urdu").
    # Empty = Urdu off: mubashir-ur stays a 503 — never a fallback voice.
    urdu_url: str = os.environ.get("XPLOCLONE_URDU_URL", "").strip().rstrip("/")
    # CPU Urdu is slow (measured RTF ~10 on 4 cores): allow long renders.
    urdu_timeout_s: int = _int_env("XPLOCLONE_URDU_TIMEOUT_S", 1800)
    # Shared secret sent to the Urdu container (audit P2). Never logged.
    urdu_token: str = os.environ.get("XPLOCLONE_URDU_TOKEN", "").strip()
    # Optional English engine Qwen3-TTS (container profile "qwen",
    # install.sh --engines qwen3-tts). Empty = not installed: choosing it is
    # a 400, never a fallback. Loads on first use, so the first job waits
    # for the load (~30 s measured) and, the very first time, the download.
    qwen_url: str = os.environ.get("XPLOCLONE_QWEN_URL", "").strip().rstrip("/")
    qwen_timeout_s: int = _int_env("XPLOCLONE_QWEN_TIMEOUT_S", 1800)
    qwen_token: str = os.environ.get("XPLOCLONE_QWEN_TOKEN", "").strip()
    # Library of generated audio (api/library.py). MAX_MB=0 turns it off.
    library_dir: str = os.environ.get("XPLOCLONE_LIBRARY_DIR", "data/library")
    library_max_mb: int = _int_env("XPLOCLONE_LIBRARY_MAX_MB", 1024)
    library_max_items: int = _int_env("XPLOCLONE_LIBRARY_MAX_ITEMS", 1000)
    # ── Jobs: watchdog and progress (2026-12-07, owner incident) ─────────
    # Single source of truth for generation time limits (audit P2-2). A
    # sentence may run for max(base, per_char x chars); once this host has a
    # measured speed for the engine, 4x that speed replaces per_char.
    # Measured on the owner's 2-vCPU host without AVX (emulated, 2026-12-03):
    # a 3.6 s Urdu sentence took 173-358 s, so the CPU defaults are generous.
    sentence_timeout_s: int = _int_env("XPLOCLONE_SENTENCE_TIMEOUT_S", 300 if _CPU else 30)
    sentence_timeout_per_char_s: float = float(
        os.environ.get("XPLOCLONE_SENTENCE_TIMEOUT_PER_CHAR_S", "15" if _CPU else "1")
    )
    # Whole job. 30 min on CPU; 5 min on GPU (the plan's 30 s would stop a
    # legitimate 5,000-character GPU job).
    job_timeout_s: int = _int_env("XPLOCLONE_JOB_TIMEOUT_S", 1800 if _CPU else 300)
    # A portal job that nobody polls for this long is stopped (closed tab).
    job_watch_timeout_s: int = _int_env("XPLOCLONE_JOB_WATCH_TIMEOUT_S", 60)
    # JSON log files for the Logs page (empty = stdout only). One file per
    # day, 7 days kept. Other services' log folders, read-only:
    # "urdu=/logs-urdu,web=/logs-web".
    log_dir: str = os.environ.get("XPLOCLONE_LOG_DIR", "").strip()
    log_dirs_other: str = os.environ.get("XPLOCLONE_LOG_DIRS", "").strip()


SETTINGS = Settings()
