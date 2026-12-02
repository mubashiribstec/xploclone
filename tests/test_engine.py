"""Engine tests — revision pin enforcement (M3) and generic load errors (m9).

No GPU, no torch, no network: the download / load steps are stubbed and
the test asserts the *wiring* — that the pinned revision is passed
through and mismatches fail loudly. A real GPU run is still required
before Gate 1.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import numpy as np

from api.config import SETTINGS
from api.engine import (
    REPO_ID,
    EngineRegistry,
    EngineUnavailable,
    fix_norm_loudness_dtype,
)


def _fresh_registry() -> EngineRegistry:
    reg = EngineRegistry()
    reg._loaded = False
    reg._turbo = None
    reg.resolved_revision = None
    reg._load_error = None
    return reg


def test_download_passes_pinned_revision(monkeypatch) -> None:
    """M3: snapshot_download must be called with the pinned repo + revision."""
    captured: dict[str, str] = {}

    fake = types.ModuleType("huggingface_hub")

    def fake_download(repo_id: str, revision: str, local_files_only: bool = False) -> str:
        if local_files_only:
            raise OSError("not in the local cache")  # forces the network path
        captured["repo_id"] = repo_id
        captured["revision"] = revision
        return f"/tmp/fake-ckpt/{revision}"

    fake.snapshot_download = fake_download  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake)

    reg = _fresh_registry()
    path = reg._download_checkpoint()
    assert captured["repo_id"] == REPO_ID
    assert captured["revision"] == SETTINGS.chatterbox_revision
    assert path == Path(f"/tmp/fake-ckpt/{SETTINGS.chatterbox_revision}")


def test_load_enforces_revision_match(monkeypatch) -> None:
    """M3: a matching snapshot loads and records the resolved revision."""
    reg = _fresh_registry()
    monkeypatch.setattr(
        reg,
        "_download_checkpoint",
        lambda: Path(f"/tmp/fake-ckpt/{SETTINGS.chatterbox_revision}"),
    )
    monkeypatch.setattr(reg, "_load_turbo", lambda ckpt_dir: object())
    reg.load_english()
    assert reg._loaded is True
    assert reg.resolved_revision == SETTINGS.chatterbox_revision


def test_load_rejects_revision_mismatch(monkeypatch) -> None:
    """M3: a snapshot whose commit differs from the pin must fail loudly."""
    reg = _fresh_registry()
    wrong = Path("/tmp/fake-ckpt/" + "0" * 40)
    monkeypatch.setattr(reg, "_download_checkpoint", lambda: wrong)
    monkeypatch.setattr(reg, "_load_turbo", lambda ckpt_dir: object())
    reg.load_english()
    assert reg._loaded is False
    assert reg.resolved_revision is None
    assert reg._load_error is not None
    assert "mismatch" in reg._load_error


def test_load_failure_message_is_generic(monkeypatch) -> None:
    """m9: a load failure must not leak internal details to the client."""
    reg = _fresh_registry()
    monkeypatch.setattr(reg, "has_reference", lambda voice_id: True)

    def boom() -> Path:
        raise RuntimeError("secret internal path /tmp/xyz, network down")

    monkeypatch.setattr(reg, "_download_checkpoint", boom)
    try:
        reg.synthesize("mubashir-en-gb", ["Hello."])
    except EngineUnavailable as exc:
        assert exc.reason == "Chatterbox Turbo failed to load. Check the server logs."
        assert "secret" not in exc.reason
        assert "/tmp/xyz" not in exc.reason
    else:  # pragma: no cover
        raise AssertionError("expected EngineUnavailable")


class _FakeTensor:
    """Minimal torch-tensor stand-in for _synthesise_one tests."""

    def __init__(self, arr: np.ndarray) -> None:
        self._arr = arr

    def squeeze(self, dim: int) -> _FakeTensor:
        return self

    def detach(self) -> _FakeTensor:
        return self

    def cpu(self) -> _FakeTensor:
        return self

    def numpy(self) -> np.ndarray:
        return self._arr


class _FakeTurbo:
    """Fake Chatterbox model: records generate() kwargs, returns a tone."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def generate(self, text: str, **kwargs: object) -> _FakeTensor:
        self.calls.append(kwargs)
        return _FakeTensor(np.zeros(2400, dtype=np.float32))


class _FakeModelWithFloat64Norm:
    """Reproduces the upstream dtype bug: norm_loudness returns float64."""

    def norm_loudness(self, wav: np.ndarray, sr: int, target_lufs: float = -27) -> np.ndarray:
        gain = np.float64(1.5)  # pyloudnorm returns np.float64
        return wav * gain


def test_norm_loudness_dtype_fix_casts_to_float32() -> None:
    """2026-10-31 bug: norm_loudness promoted float32 -> float64 and
    every synthesis failed with 'expected scalar type Double but
    found Float'. The wrapper must cast back to float32, keeping the
    gain (loudness normalisation still happens)."""
    model = _FakeModelWithFloat64Norm()
    fixed = fix_norm_loudness_dtype(model)
    assert fixed is model
    out = fixed.norm_loudness(np.zeros(100, dtype=np.float32), 24000)
    assert out.dtype == np.float32
    assert float(out[0]) == 0.0
    # Idempotent: wrapping twice does not double-wrap.
    assert fix_norm_loudness_dtype(model) is model


def test_synthesise_one_passes_norm_loudness_true() -> None:
    """The production call must keep loudness normalisation ON (the
    wrapper fixes the dtype) — it must not silently fall back to the
    test workaround norm_loudness=False."""
    reg = _fresh_registry()
    fake = _FakeTurbo()
    reg._turbo = fake
    reg._loaded = True
    pcm = reg._synthesise_one("mubashir-en-gb", "Hello.")
    assert len(pcm) == 2400 * 2
    assert len(fake.calls) == 1
    assert fake.calls[0]["norm_loudness"] is True
    assert fake.calls[0]["audio_prompt_path"].endswith("mubashir-en-gb.wav")


def test_concurrent_loads_load_the_model_once(monkeypatch) -> None:
    """Background warmup + first request must not load the model twice
    (2026-12-02): the second caller waits on the lock, then sees it loaded."""
    import threading
    import time

    reg = _fresh_registry()
    pinned = Path("/tmp/snapshots") / reg.revision
    loads = []
    monkeypatch.setattr(reg, "_download_checkpoint", lambda: pinned)

    def slow_load(ckpt_dir):  # type: ignore[no-untyped-def]
        loads.append(ckpt_dir)
        time.sleep(0.2)
        return object()

    monkeypatch.setattr(reg, "_load_turbo", slow_load)
    states = []
    threads = [threading.Thread(target=reg.load_english) for _ in range(3)]
    for t in threads:
        t.start()
    time.sleep(0.05)
    states.append(reg.load_state)
    for t in threads:
        t.join()
    assert len(loads) == 1
    assert states == ["loading"]
    assert reg.load_state == "loaded"


def test_load_state_failed_then_recovers(monkeypatch) -> None:
    reg = _fresh_registry()
    assert reg.load_state == "not_loaded"

    def boom():  # type: ignore[no-untyped-def]
        raise OSError("network down")

    monkeypatch.setattr(reg, "_download_checkpoint", boom)
    reg.load_english()
    assert reg.load_state == "failed"
    monkeypatch.setattr(reg, "_download_checkpoint", lambda: Path("/tmp/snapshots") / reg.revision)
    monkeypatch.setattr(reg, "_load_turbo", lambda ckpt_dir: object())
    reg.load_english()  # the next attempt retries
    assert reg.load_state == "loaded"


def test_health_reports_engine_state(client) -> None:
    body = client.get("/health").json()
    assert body["engine_state"] in {"loaded", "loading", "failed", "not_loaded"}


def test_cached_pinned_snapshot_loads_without_network(monkeypatch) -> None:
    """2026-12-02: a pinned snapshot already on disk must load with no
    network call (VM reboot before the network is up, HF rate limit)."""
    calls: list[bool] = []
    fake = types.ModuleType("huggingface_hub")

    def fake_download(repo_id: str, revision: str, local_files_only: bool = False) -> str:
        calls.append(local_files_only)
        if not local_files_only:
            raise AssertionError("network download attempted for a cached snapshot")
        return f"/tmp/fake-ckpt/{revision}"

    fake.snapshot_download = fake_download  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake)
    reg = _fresh_registry()
    assert reg._download_checkpoint() == Path(f"/tmp/fake-ckpt/{SETTINGS.chatterbox_revision}")
    assert calls == [True]


def test_warmup_retries_a_failed_load(monkeypatch) -> None:
    reg = _fresh_registry()
    attempts = {"n": 0}

    def flaky():  # type: ignore[no-untyped-def]
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise OSError("429 Too Many Requests")
        return Path("/tmp/snapshots") / reg.revision

    monkeypatch.setattr(reg, "_download_checkpoint", flaky)
    monkeypatch.setattr(reg, "_load_turbo", lambda ckpt_dir: object())
    reg.warmup(retry_delays_s=(0.0, 0.0, 0.0, 0.0))
    assert attempts["n"] == 3
    assert reg.load_state == "loaded"


def test_warmup_gives_up_after_the_last_retry(monkeypatch) -> None:
    reg = _fresh_registry()
    attempts = {"n": 0}

    def down():  # type: ignore[no-untyped-def]
        attempts["n"] += 1
        raise OSError("network down")

    monkeypatch.setattr(reg, "_download_checkpoint", down)
    reg.warmup(retry_delays_s=(0.0, 0.0))
    assert attempts["n"] == 3  # first try + 2 retries
    assert reg.load_state == "failed"
