"""Engine layer — Chatterbox Turbo for English, nothing for Urdu (yet).

Chatterbox code is pinned to git master commit
``5de7a54aa4e5e2baadb0182dde554908b48b85c2`` (2026-10-31, verified in
the sample-test venv): PyPI chatterbox-tts 0.1.7 has NO Nano support
(``from_local`` hardcodes ``t3_turbo_v1.safetensors``; Nano ships
``t3_nano_v1.safetensors``), so the 0.1.7 pin was dropped — see
``pyproject.toml`` and ``docs/BUILD-LOG.md``. The master code supports
both Turbo (``from_local(ckpt, device)``) and Nano
(``from_local(ckpt, device, nano=True)``) and ``from_pretrained``.

- ``generate(text, audio_prompt_path=...)`` returns a torch tensor of
  24 kHz audio (``S3GEN_SR = 24000``) and applies the PerTh implicit
  watermark inside ``generate()`` — the watermark is preserved by
  design; this code never strips it and never re-encodes lossily.
  Prosody: ``generate()`` accepts ``exaggeration`` / ``cfg_weight``
  but Turbo/Nano IGNORE them (warning in the code; ``emotion_adv``
  is off in Turbo, ``cfg_weight`` hardcoded 0.0 in
  ``inference_turbo``). The sampling knobs they DO honour are
  ``temperature`` / ``top_p`` / ``top_k`` / ``repetition_penalty`` —
  see ``api/prosody.py``. The full ChatterboxTTS (500M) honours
  exaggeration/CFG; it is a Phase 2 candidate, not in this build.
- ``REPO_ID = "ResembleAI/chatterbox-turbo"``.

Dtype bug (fixed 2026-10-31, was a 503 on EVERY synthesis):
``prepare_conditionals`` calls ``norm_loudness()``, which multiplies
the float32 reference by a ``numpy.float64`` gain (pyloudnorm returns
np.float64) → float64 audio → the s3tokenizer matmuls float32 mel
filters against float64 magnitudes → ``RuntimeError: expected scalar
type Double but found Float``. The fix is in this module:
``fix_norm_loudness_dtype`` wraps the loaded model's
``norm_loudness`` so its output is cast back to float32, preserving
loudness normalisation (the earlier test workaround of
``norm_loudness=False`` is NOT used in production). Regression test
in ``tests/test_engine.py``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Generator
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import cancel_hooks
from .audio import SAMPLE_RATE, float_samples_to_pcm16
from .chunking import split_pause
from .config import SETTINGS
from .encode import change_speed
from .engines import QWEN_ID
from .logging_config import logger
from .prosody import (
    DEFAULT_PROSODY,
    TURBO_CFG_EFFECTIVE,
    TURBO_EXAGGERATION_EFFECTIVE,
    ProsodySettings,
)
from .proxy_env import sanitise_no_proxy
from .qwen_client import QwenEngine
from .urdu_client import UrduEngine, UrduEngineError
from .voices import URDU_VOICE_ID, all_voices, is_english, is_urdu

REPO_ID = "ResembleAI/chatterbox-turbo"
REPO_ID_NANO = "ResembleAI/chatterbox-nano"
# Chatterbox code pin (git master commit, verified 2026-10-31 in the
# sample-test venv: Nano support present, Turbo path intact). Must
# match pyproject.toml / Dockerfile.cpu.
CHATTERBOX_CODE_COMMIT = "5de7a54aa4e5e2baadb0182dde554908b48b85c2"
# Background warmup retries after a failed model load (about 7.5 min total).
WARMUP_RETRY_DELAYS_S: tuple[float, ...] = (15.0, 30.0, 60.0, 120.0, 240.0)


def fix_norm_loudness_dtype(model: Any) -> Any:
    """Wrap ``model.norm_loudness`` so it always returns float32 audio.

    Upstream bug: ``norm_loudness`` multiplies the float32 reference
    by a numpy.float64 gain, returning float64; the s3tokenizer then
    fails with ``RuntimeError: expected scalar type Double but found
    Float`` on every synthesis (GPU and CPU alike). Casting the
    result back to float32 preserves the loudness normalisation and
    fixes the crash. Idempotent (a wrapped method is not wrapped
    twice). Returns the model, for chaining.
    """
    orig = getattr(model, "norm_loudness", None)
    if orig is None or getattr(orig, "_xploclone_f32_fixed", False):
        return model

    def _norm_loudness_f32(wav: Any, sr: int, target_lufs: float = -27) -> Any:
        import numpy as np

        out = orig(wav, sr, target_lufs)
        if out is None:
            return out
        return np.asarray(out, dtype=np.float32)

    _norm_loudness_f32._xploclone_f32_fixed = True  # type: ignore[attr-defined]
    model.norm_loudness = _norm_loudness_f32  # type: ignore[attr-defined]
    return model


def _set_torch_threads() -> None:
    """On CPU, cap torch threads to the configured value (0 = default).

    Called lazily at first engine load, never at import time, so unit
    tests without torch are unaffected. Guarded: if torch is missing
    or refuses, log and continue with torch's default.
    """
    if SETTINGS.device != "cpu" or SETTINGS.torch_threads <= 0:
        return
    try:
        import torch

        torch.set_num_threads(SETTINGS.torch_threads)
        logger.info(
            "torch threads set",
            extra={"fields": {"threads": SETTINGS.torch_threads}},
        )
    except Exception as exc:  # noqa: BLE001 — threads are a hint, not a gate
        logger.error(
            "torch thread config failed",
            extra={"fields": {"error": f"{type(exc).__name__}: {exc}"}},
        )


#: Set by the HTTP handler to an Event that fires when the client has gone
#: (2026-12-02). asyncio.to_thread copies context vars into the worker thread,
#: so synthesize_stream can stop between chunks instead of finishing work
#: nobody will receive while holding the single synthesis slot. Since
#: 2026-12-07 it is also checked INSIDE the model call (api/cancel_hooks.py),
#: so a cancelled chunk stops within about one transformer layer.
SYNTHESIS_CANCEL: ContextVar[threading.Event | None] = ContextVar(
    "xploclone_synthesis_cancel", default=None
)
#: The job this synthesis belongs to (api/jobs.py); sent to the Urdu service
#: so it can be cancelled and report progress there too.
CURRENT_JOB_ID: ContextVar[str | None] = ContextVar("xploclone_job_id", default=None)
#: Called after each chunk: (index, chunk_text, pcm16, seconds).
CHUNK_DONE: ContextVar[Any] = ContextVar("xploclone_chunk_done", default=None)
#: Called once the engine is loaded and generation starts (job stage).
ON_LOADED: ContextVar[Any] = ContextVar("xploclone_on_loaded", default=None)
#: The engine chosen for this job (api/engines.py), e.g. "qwen3-tts-1.7b".
#: None = the voice's default engine. One job, one engine, start to end.
ENGINE_CHOICE: ContextVar[str | None] = ContextVar("xploclone_engine_choice", default=None)


# ── Watermark labels, per engine (audit P0-1, 2026-12-03) ──────────────────
# Measured with scripts/benchmark/watermark_survival.py in the CPU API image
# (resemble-perth @ ff1c8ac): a real Chatterbox Nano output scored PerTh 1.0
# as-is and after 16 kHz resampling, 8 kHz mu-law (phone line) and MP3
# 128k/64k round trips; the unwatermarked reference scored 0.0 throughout;
# OmniVoice (Urdu) output scored 0.0 — it had NO marking. Labels say only
# what was measured for that engine:
#   perth-preserved   applied and survival-tested (that engine, that path)
#   perth-unverified  applied by the engine, survival not yet tested
#   none              no marking — never present this audio as real speech
WATERMARK_BY_ENGINE = {"nano": "perth-preserved", "turbo": "perth-unverified"}
# Qwen3-TTS output is PerTh-marked by the API (_synthesise_qwen). Measured
# 2026-12-14 on real Qwen output: 1.0 as-is, after 16 kHz, 8 kHz mu-law and
# MP3 128k/64k; the unmarked Qwen control scored 0.0 (docs/BUILD-LOG.md).
QWEN_WATERMARK = "perth-preserved"


def _perth_watermarker() -> Any | None:
    """PerTh embedder (same pinned library Chatterbox uses), or None."""
    global _PERTH
    if _PERTH is None:
        try:
            import perth

            _PERTH = perth.PerthImplicitWatermarker()
        except Exception as exc:  # noqa: BLE001 — absent in the test env
            logger.error(
                "PerTh unavailable: Urdu output will be labelled watermark=none",
                extra={"fields": {"error": f"{type(exc).__name__}: {exc}"}},
            )
            _PERTH = False
    return _PERTH or None


_PERTH: Any = None


def mark_pcm16(pcm16: bytes, sample_rate: int) -> bytes | None:
    """Apply PerTh to PCM16 audio; None if the embedder is unavailable."""
    import numpy as np

    wm = _perth_watermarker()
    if wm is None or not pcm16:
        return None
    signal = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
    marked = np.asarray(wm.apply_watermark(signal, sample_rate=sample_rate), dtype=np.float32)
    return (np.clip(np.nan_to_num(marked), -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


class SynthesisCancelled(Exception):
    """The job was cancelled (user, timeout, or the client went away)."""


class EngineUnavailable(Exception):
    """Raised when a voice has no loaded engine. Maps to 503."""

    def __init__(self, voice_id: str, reason: str) -> None:
        super().__init__(reason)
        self.voice_id = voice_id
        self.reason = reason
        self.code = "engine_unavailable"


@dataclass
class SynthesisResult:
    pcm16: bytes
    sample_rate: int = SAMPLE_RATE
    latency_ms: float = 0.0
    # Per engine, from EngineRegistry.watermark_label (audit P0-1). Never
    # claim "perth-preserved" for an engine/path that was not measured.
    watermark: str = "perth-unverified"
    chunks: int = 1
    # Prosody that was requested for this synthesis. exaggeration /
    # cfg_weight are recorded as NOT effective on Turbo 0.1.7 (see
    # api/prosody.py) — the audible variation came from temperature /
    # top_p / repetition_penalty. Never report a preset as changing
    # exaggeration or CFG on this engine.
    prosody: ProsodySettings = DEFAULT_PROSODY
    exaggeration_effective: bool = TURBO_EXAGGERATION_EFFECTIVE
    cfg_effective: bool = TURBO_CFG_EFFECTIVE


@dataclass
class EngineRegistry:
    """Holds the loaded engines and the reference-clip paths."""

    ref_dir: Path = field(default_factory=lambda: Path(SETTINGS.ref_dir))
    device: str = SETTINGS.device
    revision: str = SETTINGS.chatterbox_revision
    # "turbo" (350M, GPU prod) or "nano" (110M, CPU test mode).
    # Nano uses the same ChatterboxTurboTTS class with nano=True
    # (HF ResembleAI/chatterbox-nano, MIT). Unknown values fall back
    # to turbo loudly at load time — never silently.
    engine_name: str = SETTINGS.engine
    nano_revision: str = SETTINGS.chatterbox_nano_revision
    _turbo: Any = None
    _loaded: bool = False
    _load_error: str | None = None
    # Full commit SHA of the weights actually loaded, or None if the
    # engine has not loaded. Must equal ``revision`` when loaded (M3).
    resolved_revision: str | None = None
    load_seconds: float | None = None
    # Reference-clip stat cache: (voice_id -> (mtime_ns, size)). The
    # reference audio is re-encoded by generate() on every chunk (the
    # 0.1.7 API takes audio_prompt_path per call and exposes no
    # embedding object to cache), so this only avoids repeated
    # stat() calls in has_reference(); it does NOT claim the
    # embedding is cached. Identical-request audio caching lives in
    # api/cache.py instead.
    _ref_stat_cache: dict[str, tuple[int, int]] = field(default_factory=dict)
    # One load at a time: a background startup warmup and the first
    # request can both call load_english(); without the lock both would
    # download and load the model (twice the RAM on a small CPU VM).
    _load_lock: threading.Lock = field(default_factory=threading.Lock)
    # Urdu: a separate OmniVoice container (api/urdu_client.py). Off when
    # XPLOCLONE_URDU_URL is empty — then mubashir-ur is a 503, never a fallback.
    urdu: UrduEngine = field(
        default_factory=lambda: UrduEngine(
            SETTINGS.urdu_url, SETTINGS.urdu_timeout_s, SETTINGS.urdu_token
        )
    )
    # Optional English engine (qwen_engine/server.py). Off when
    # XPLOCLONE_QWEN_URL is empty — then choosing it is a 400.
    qwen: QwenEngine = field(
        default_factory=lambda: QwenEngine(
            SETTINGS.qwen_url, SETTINGS.qwen_timeout_s, SETTINGS.qwen_token
        )
    )
    _loading: bool = False

    @property
    def load_state(self) -> str:
        """'loaded' | 'loading' | 'failed' | 'not_loaded' — for /health.

        'failed' only says that the last attempt failed; the next request
        retries. The error detail stays in the server log (m9).
        """
        if self._loaded:
            return "loaded"
        if self._loading:
            return "loading"
        if self._load_error is not None:
            return "failed"
        return "not_loaded"

    @property
    def _is_nano(self) -> bool:
        return self.engine_name == "nano"

    @property
    def _repo_id(self) -> str:
        return REPO_ID_NANO if self._is_nano else REPO_ID

    @property
    def pinned_revision(self) -> str:
        """The revision pin of the engine in use (shown in /health)."""
        return self._pinned_revision

    @property
    def _pinned_revision(self) -> str:
        # Nano: empty pin means "record the resolved commit, pin it
        # before Gate 1" — see config.py. Turbo: always pinned.
        return self.nano_revision if self._is_nano else self.revision

    def reference_path(self, voice_id: str) -> Path:
        return self.ref_dir / f"{voice_id}.wav"

    def reference_fingerprint(self, voice_id: str) -> str:
        """Changes whenever the voice's active recording changes; part of the
        audio-cache key (a job that started before the change must not leave
        the OLD voice in the cache for the new one — audit 2026-12-23)."""
        try:
            st = self.reference_path(voice_id).stat()
        except OSError:
            return "none"
        return f"{st.st_mtime_ns:x}-{st.st_size:x}"

    def has_reference(self, voice_id: str) -> bool:
        path = self.reference_path(voice_id)
        try:
            stat = path.stat()
        except OSError:
            self._ref_stat_cache.pop(voice_id, None)
            return False
        if stat.st_size <= 0:
            return False
        cached = self._ref_stat_cache.get(voice_id)
        if cached is not None and cached == (stat.st_mtime_ns, stat.st_size):
            return True
        self._ref_stat_cache[voice_id] = (stat.st_mtime_ns, stat.st_size)
        return path.is_file()

    def urdu_transcript(self, voice_id: str = URDU_VOICE_ID) -> str:
        """What is said in an Urdu voice's reference clip (OmniVoice needs it)."""
        try:
            return (self.ref_dir / f"{voice_id}.txt").read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def urdu_ready(self, voice_id: str = URDU_VOICE_ID) -> bool:
        return (
            self.urdu.configured
            and self.has_reference(voice_id)
            and bool(self.urdu_transcript(voice_id))
            and self.urdu.state() == "loaded"
        )

    def status(self, voice_id: str) -> str:
        """'loaded' | 'unavailable' — as reported by GET /v1/voices."""
        if is_urdu(voice_id):
            return "loaded" if self.urdu_ready(voice_id) else "unavailable"
        if is_english(voice_id):
            return "loaded" if (self._loaded and self.has_reference(voice_id)) else "unavailable"
        return "unavailable"

    def _download_checkpoint(self) -> Path:
        """Download the pinned revision. Fails loudly on any mismatch.

        Turbo: revision is always pinned (M3). Nano: pinned to the
        snapshot commit downloaded and tested 2026-10-31 (see
        config.py); an empty pin downloads the repo default and the
        resolved commit is recorded — the operator must pin it
        before Gate 1.
        """
        # httpx crashes on bare-IPv6 NO_PROXY entries — sanitise again
        # here in case the environment changed after import.
        sanitise_no_proxy()
        from huggingface_hub import snapshot_download  # lazy, GPU-only dep

        revision = self._pinned_revision or None
        if revision:
            # Pinned commit already in the local cache: load it with NO
            # network call (2026-12-02). Otherwise every start — e.g. after
            # a VM reboot, before its network is up, or while Hugging Face
            # rate-limits (HTTP 429, seen in testing) — failed the load
            # even though the exact weights were already on disk.
            try:
                return Path(
                    snapshot_download(
                        repo_id=self._repo_id, revision=revision, local_files_only=True
                    )
                )
            except Exception:  # noqa: BLE001 — not cached yet: download below
                pass
        return Path(snapshot_download(repo_id=self._repo_id, revision=revision))

    def _load_turbo(self, ckpt_dir: Path) -> Any:
        from chatterbox.tts_turbo import ChatterboxTurboTTS  # lazy, GPU-only

        if not self._is_nano:
            model = ChatterboxTurboTTS.from_local(str(ckpt_dir), device=self.device)
            return fix_norm_loudness_dtype(model)
        # Nano shares the Turbo class (git-master code, commit
        # CHATTERBOX_CODE_COMMIT): from_local(ckpt, device, nano=True)
        # loads t3_nano_v1.safetensors with the GPT2_small config.
        # PyPI 0.1.7 has no nano kwarg — if this TypeError fires, the
        # installed chatterbox is too old; the plain fallback below
        # will then fail on the Nano weights, loudly, by design.
        try:
            model = ChatterboxTurboTTS.from_local(  # type: ignore[call-arg]
                str(ckpt_dir), device=self.device, nano=True
            )
        except TypeError:
            logger.error(
                "nano from_local has no nano kwarg — installed chatterbox "
                "predates Nano support; install git master "
                f"{CHATTERBOX_CODE_COMMIT} (see pyproject.toml)",
                extra={"fields": {"engine": "nano"}},
            )
            model = ChatterboxTurboTTS.from_local(str(ckpt_dir), device=self.device)
        return fix_norm_loudness_dtype(model)

    def load_english(self) -> None:
        """Load the selected engine once, at the pinned revision. Safe to call
        repeatedly and from several threads (one load at a time)."""
        if self._loaded:
            return
        with self._load_lock:
            if self._loaded:  # another thread finished the load while we waited
                return
            self._loading = True
            try:
                self._load_english_locked()
            finally:
                self._loading = False

    def _load_english_locked(self) -> None:
        if self.engine_name not in ("turbo", "nano"):
            self._load_error = f"Unknown engine: {self.engine_name!r} (want turbo|nano)"
            logger.error("engine load failed", extra={"fields": {"error": self._load_error}})
            return
        _set_torch_threads()
        load_started = time.monotonic()
        try:
            ckpt_dir = self._download_checkpoint()
            # snapshot_download returns .../snapshots/<commit-sha>/ — the
            # directory name IS the resolved commit. Enforce the pin.
            if self._pinned_revision and ckpt_dir.name != self._pinned_revision:
                raise RuntimeError(
                    f"Chatterbox revision mismatch: expected {self._pinned_revision}, "
                    f"downloaded {ckpt_dir.name}"
                )
            self._turbo = self._load_turbo(ckpt_dir)
            # Cancel/progress hooks on every transformer layer (2026-12-07).
            hooked = cancel_hooks.install(cancel_hooks.roots_of(self._turbo))
            self.resolved_revision = ckpt_dir.name
            self._load_error = None
            self._loaded = True
            self.load_seconds = round(time.monotonic() - load_started, 1)
            logger.info(
                "model loaded",
                extra={
                    "fields": {
                        "engine": f"chatterbox-{self.engine_name}",
                        "revision": ckpt_dir.name,
                        "seconds": self.load_seconds,
                        "cancel_hooks": hooked,
                    }
                },
            )
        except Exception as exc:  # noqa: BLE001 — record, do not crash startup
            # Log the full error server-side; clients get only a generic
            # message (m9) — never leak paths / repo / network details.
            logger.error(
                "engine load failed",
                extra={"fields": {"error": f"{type(exc).__name__}: {exc}"}},
            )
            self._load_error = f"{type(exc).__name__}: {exc}"
            self._loaded = False
            self.resolved_revision = None

    def warmup(self, retry_delays_s: tuple[float, ...] = WARMUP_RETRY_DELAYS_S) -> None:
        """Optional startup warmup (m7): load the model, and — if enabled
        and a reference clip exists — run one short generation so the
        first real request does not pay the cold-start cost.

        A failed load is retried with backoff (2026-12-02): the first
        download on a fresh VM can hit a transient network error or a
        Hugging Face rate limit (HTTP 429, seen in testing). Each failure
        is logged; /health says "failed" between attempts.
        """
        self.load_english()
        for delay in retry_delays_s:
            if self._loaded or self.engine_name not in ("turbo", "nano"):
                break
            logger.info("engine load retry scheduled", extra={"fields": {"retry_in_s": delay}})
            time.sleep(delay)
            self.load_english()
        if not SETTINGS.warmup_generate or not self._loaded or self._turbo is None:
            return
        for voice_id in [v.voice_id for v in all_voices() if is_english(v.voice_id)]:
            if self.has_reference(voice_id):
                try:
                    ref_path = str(self.reference_path(voice_id))
                    self._turbo.generate("Hello.", audio_prompt_path=ref_path)
                except Exception as exc:  # noqa: BLE001 — warmup must never crash startup
                    logger.error(
                        "engine warmup generate failed",
                        extra={"fields": {"error": f"{type(exc).__name__}: {exc}"}},
                    )
                return

    def _wants_qwen(self, voice_id: str) -> bool:
        return is_english(voice_id) and ENGINE_CHOICE.get() == QWEN_ID

    def ensure_loaded(self, voice_id: str) -> None:
        """Validate voice/reference and load the engine, or raise 503."""
        if is_urdu(voice_id):
            self._ensure_urdu(voice_id)
            return
        if self._wants_qwen(voice_id):
            self._ensure_qwen(voice_id)
            return
        if not is_english(voice_id):
            raise EngineUnavailable(voice_id, f"Unknown voice: {voice_id}")
        if not self.has_reference(voice_id):
            raise EngineUnavailable(
                voice_id,
                f"No recording for {voice_id} yet. Upload a recording of your own "
                "voice on the Voices page (or: install.sh --voice FILE).",
            )
        self.load_english()
        if not self._loaded or self._turbo is None:
            # Generic message only — the detailed error is in the logs (m9).
            raise EngineUnavailable(
                voice_id,
                "Chatterbox Turbo failed to load. Check the server logs.",
            )

    def _ensure_urdu(self, voice_id: str = URDU_VOICE_ID) -> None:
        if not self.urdu.configured:
            raise EngineUnavailable(
                voice_id,
                "The Urdu engine is not installed. Re-run the installer with --urdu "
                "(docs/URDU-ENGINE.md). No fallback voice is used.",
            )
        if not self.has_reference(voice_id) or not self.urdu_transcript(voice_id):
            raise EngineUnavailable(
                voice_id,
                "No Urdu reference recording yet. Upload one (with what you say in it) "
                "on the Voices page.",
            )
        state = self.urdu.state(max_age_s=0.0)
        if state != "loaded":
            raise EngineUnavailable(
                voice_id,
                f"The Urdu engine is {state.replace('_', ' ')}. Check the Health page.",
            )

    def _ensure_qwen(self, voice_id: str) -> None:
        if not self.qwen.configured:
            raise EngineUnavailable(
                voice_id, "Qwen3-TTS is not installed (install.sh --engines qwen3-tts)."
            )
        if not self.has_reference(voice_id):
            raise EngineUnavailable(
                voice_id, f"No recording for {voice_id} yet. Upload one on the Voices page."
            )
        ok, state = self.qwen.ready_to_run()
        if not ok:
            raise EngineUnavailable(
                voice_id, f"The Qwen3-TTS engine is {state.replace('_', ' ')}. See Health."
            )
        if self.qwen.state(max_age_s=0.0) != "loaded":
            try:
                self.qwen.load()  # job stage stays "loading" meanwhile
            except UrduEngineError as exc:
                raise EngineUnavailable(
                    voice_id, f"Qwen3-TTS could not load ({exc.code}): {exc.message}"
                ) from exc

    def _synthesise_qwen(self, chunk: str, voice_id: str) -> bytes:
        try:
            pcm, sample_rate = self.qwen.synthesize_en(
                chunk, ref_file=f"{voice_id}.wav", job_id=CURRENT_JOB_ID.get()
            )
        except UrduEngineError as exc:
            if exc.code == "cancelled":
                raise SynthesisCancelled(voice_id) from exc
            raise EngineUnavailable(voice_id, f"Qwen3-TTS failed ({exc.code}): {exc}") from exc
        if sample_rate != SAMPLE_RATE:
            raise RuntimeError(f"Qwen engine returned {sample_rate} Hz, expected {SAMPLE_RATE}")
        # Qwen3-TTS adds no watermark: PerTh is applied here, like Urdu.
        marked = mark_pcm16(pcm, sample_rate)
        return marked if marked is not None else pcm

    def _synthesise_urdu(self, chunk: str, voice_id: str = URDU_VOICE_ID) -> bytes:
        try:
            pcm, sample_rate = self.urdu.synthesize(
                chunk,
                self.urdu_transcript(voice_id),
                ref_file=f"{voice_id}.wav",
                job_id=CURRENT_JOB_ID.get(),
            )
        except UrduEngineError as exc:
            if exc.code == "cancelled":
                raise SynthesisCancelled(voice_id) from exc
            raise EngineUnavailable(voice_id, f"Urdu synthesis failed ({exc.code}).") from exc
        if sample_rate != SAMPLE_RATE:
            # Never mislabel audio: the whole pipeline assumes SAMPLE_RATE.
            raise RuntimeError(f"Urdu engine returned {sample_rate} Hz, expected {SAMPLE_RATE}")
        # OmniVoice adds no watermark: mark it here with PerTh (audit P0-1).
        marked = mark_pcm16(pcm, sample_rate)
        return marked if marked is not None else pcm

    def engine_label(self, voice_id: str) -> str:
        """The engine that serves THIS voice (audit P2: the telephony stream
        reported the English engine for Urdu requests)."""
        if is_urdu(voice_id):
            # The web UI reads "omnivoice" as "Urdu engine installed".
            return "omnivoice" if self.urdu.configured else "omnivoice-not-installed"
        if self._wants_qwen(voice_id):
            return QWEN_ID
        return f"chatterbox-{self.engine_name}"

    def watermark_label(self, voice_id: str) -> str:
        """What is true about the marking of THIS voice's output."""
        if is_urdu(voice_id):
            # Measured after this change: PerTh-marked OmniVoice output scored
            # 1.0 as-is and through mu-law 8 kHz and MP3 (docs/BUILD-LOG.md).
            return "perth-preserved" if _perth_watermarker() is not None else "none"
        if self._wants_qwen(voice_id):
            return QWEN_WATERMARK if _perth_watermarker() is not None else "none"
        return WATERMARK_BY_ENGINE.get(self.engine_name, "perth-unverified")

    def _synthesise_one(
        self, voice_id: str, chunk: str, prosody: ProsodySettings = DEFAULT_PROSODY
    ) -> bytes:
        """One chunk as heard: the engine's speech at the chosen speed, plus
        the pause the writer put after it (api/chunking.py)."""
        text, pause_s = split_pause(chunk)
        pcm = self._speak(voice_id, text, prosody) if text else b""
        pcm = change_speed(pcm, SAMPLE_RATE, prosody.speed)
        return pcm + b"\x00\x00" * round(pause_s * SAMPLE_RATE)

    def _speak(
        self, voice_id: str, chunk: str, prosody: ProsodySettings = DEFAULT_PROSODY
    ) -> bytes:
        """Generate one chunk. Caller must have called _ensure_loaded.

        All sampling knobs are passed to ``generate()``: Turbo 0.1.7
        honours temperature / top_p / top_k / repetition_penalty and
        warns that it ignores exaggeration / cfg_weight (see
        api/prosody.py). Passing them anyway keeps the call correct
        if the engine is ever swapped for the full Chatterbox model,
        which does honour them — and the result records that they
        were NOT effective here, so nothing downstream can claim
        otherwise.
        """
        if is_urdu(voice_id):
            # Urdu: its own engine. Style presets are Chatterbox sampling
            # knobs and do not apply here.
            return self._synthesise_urdu(chunk, voice_id)
        if self._wants_qwen(voice_id):
            return self._synthesise_qwen(chunk, voice_id)
        assert self._turbo is not None  # guaranteed by _ensure_loaded
        ref = str(self.reference_path(voice_id))
        # norm_loudness=True is EXPLICIT here (it is the default, but
        # the default once hid a crash): the model's norm_loudness is
        # wrapped by fix_norm_loudness_dtype at load time so its
        # output is float32 — without the wrapper, every synthesis
        # failed with "expected scalar type Double but found Float"
        # (fixed 2026-10-31). Do not "simplify" this to
        # norm_loudness=False: loudness normalisation is part of the
        # voice conditioning, and the wrapper keeps it working.
        try:
            with cancel_hooks.watching(SYNTHESIS_CANCEL.get()):
                wav = self._generate_english(chunk, ref, prosody)
        except cancel_hooks.CancelledInModel as exc:
            raise SynthesisCancelled(voice_id) from exc
        arr = wav.squeeze(0).detach().cpu().numpy()
        # Clip before casting (m11): a raw (arr * 32767).astype(int16)
        # wraps on samples > ±1.0 and produces clicks.
        return float_samples_to_pcm16(arr.tolist())

    def _generate_english(self, chunk: str, ref: str, prosody: ProsodySettings) -> Any:
        assert self._turbo is not None
        return self._turbo.generate(
            chunk,
            audio_prompt_path=ref,
            exaggeration=prosody.exaggeration,
            cfg_weight=prosody.cfg_weight,
            temperature=prosody.temperature,
            top_p=prosody.top_p,
            top_k=prosody.top_k,
            repetition_penalty=prosody.repetition_penalty,
            norm_loudness=True,
        )

    def synthesize_one(
        self, voice_id: str, chunk: str, prosody: ProsodySettings = DEFAULT_PROSODY
    ) -> bytes:
        """Generate one chunk (public, for per-sentence HTTP streaming).

        Caller must have called ensure_loaded() first.
        """
        return self._synthesise_one(voice_id, chunk, prosody)

    def synthesize_stream(
        self,
        voice_id: str,
        chunks: list[str],
        prosody: ProsodySettings = DEFAULT_PROSODY,
    ) -> Generator[bytes]:
        """Yield PCM16 bytes per chunk, in order.

        A generator (not a list): the HTTP layer can send the first
        chunk before the last one is synthesised. Each chunk is still
        generated synchronously by the caller (via to_thread, one
        chunk at a time) — this does not make the model faster, it
        only removes the wait-for-everything before the first byte.
        """
        self.ensure_loaded(voice_id)
        cancel = SYNTHESIS_CANCEL.get()
        on_done = CHUNK_DONE.get()
        for index, chunk in enumerate(chunks):
            if cancel is not None and cancel.is_set():
                raise SynthesisCancelled(voice_id)
            started = time.monotonic()
            pcm = self._synthesise_one(voice_id, chunk, prosody)
            if on_done is not None:
                on_done(index, chunk, pcm, time.monotonic() - started)
            yield pcm

    def synthesize(
        self,
        voice_id: str,
        chunks: list[str],
        prosody: ProsodySettings = DEFAULT_PROSODY,
    ) -> SynthesisResult:
        """Synthesise chunked text in one voice. Returns concatenated PCM16."""
        self.ensure_loaded(voice_id)
        loaded = ON_LOADED.get()
        if loaded is not None:
            loaded()
        started = time.monotonic()
        pcm_parts = list(self.synthesize_stream(voice_id, chunks, prosody))
        latency_ms = (time.monotonic() - started) * 1000.0
        return SynthesisResult(
            pcm16=b"".join(pcm_parts),
            sample_rate=SAMPLE_RATE,
            latency_ms=latency_ms,
            watermark=self.watermark_label(voice_id),
            chunks=len(chunks),
            prosody=prosody,
            exaggeration_effective=TURBO_EXAGGERATION_EFFECTIVE,
            cfg_effective=TURBO_CFG_EFFECTIVE,
        )


REGISTRY = EngineRegistry()
