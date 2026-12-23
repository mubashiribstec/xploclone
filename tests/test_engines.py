"""Engine registry: many installed, one per job, never a silent switch (2026-12-07).

The optional English engine (Qwen3-TTS) is a fake here; the real service is
tested in test_qwen_engine_server.py and on the real path (docs/BUILD-LOG.md).
"""

from __future__ import annotations

import io
import types
import wave
from pathlib import Path

import pytest

from api import engines
from api.audio import sine_pcm16
from api.engine import ENGINE_CHOICE, REGISTRY, EngineRegistry
from api.urdu_client import UrduEngineError
from tests.conftest import AUTH

QWEN = engines.QWEN_ID


class FakeQwen:
    def __init__(self, configured: bool = True, state: str = "not_loaded") -> None:
        self.url = "http://qwen.test" if configured else ""
        self._state = state
        self.calls: list[tuple[str, str, str | None]] = []
        self.cancelled: list[str] = []
        self.fail_with: str | None = None
        self.fail_load: str | None = None
        self.last_health: dict[str, object] = {}

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def state(self, max_age_s: float = 3.0) -> str:
        return self._state

    def ready_to_run(self) -> tuple[bool, str]:
        return (self._state != "unreachable", self._state)

    def synthesize_en(self, text: str, ref_file: str, job_id: str | None = None):  # type: ignore[no-untyped-def]
        if self.fail_with:
            raise UrduEngineError(self.fail_with, "nope")
        self.calls.append((text, ref_file, job_id))
        return sine_pcm16(0.2), 24000

    def load(self) -> None:
        self.loads = getattr(self, "loads", 0) + 1
        if self.fail_load:
            raise UrduEngineError(self.fail_load, "only 7.2 GB free, needs 8.0 GB")
        self._state = "loaded"

    def cancel(self, job_id: str) -> bool:
        self.cancelled.append(job_id)
        return True

    def progress(self, job_id: str) -> dict[str, object] | None:
        return {"state": "generating", "fraction": 0.5, "estimated": True}

    def unload(self) -> bool:
        return True


class _Tensor:
    """Just enough of a torch tensor for EngineRegistry._synthesise_one."""

    def squeeze(self, _dim: int) -> _Tensor:
        return self

    def detach(self) -> _Tensor:
        return self

    def cpu(self) -> _Tensor:
        return self

    def numpy(self):  # type: ignore[no-untyped-def]
        import numpy as np

        return np.zeros(2400, dtype=np.float32)


def _wav(path: Path) -> None:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(24000)
        w.writeframes(sine_pcm16(1.0))
    path.write_bytes(buf.getvalue())


@pytest.fixture()
def qwen(client, tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    """Real routing (EngineRegistry methods) with a fake Qwen service; the
    Chatterbox path stays faked and records that it was NOT used."""
    ref = tmp_path / "reference"
    ref.mkdir()
    _wav(ref / "mubashir-en-us.wav")
    fake = FakeQwen()
    chatterbox_used: list[str] = []
    monkeypatch.setattr(REGISTRY, "ref_dir", ref)
    monkeypatch.setattr(REGISTRY, "qwen", fake)
    for name in ("synthesize", "synthesize_one", "ensure_loaded", "has_reference"):
        monkeypatch.setattr(
            REGISTRY, name, types.MethodType(getattr(EngineRegistry, name), REGISTRY)
        )
    monkeypatch.setattr(REGISTRY, "load_english", lambda: chatterbox_used.append("load"))
    monkeypatch.setattr(REGISTRY, "_loaded", True)
    monkeypatch.setattr(REGISTRY, "_turbo", object())

    def fake_english(chunk, ref_path, prosody):  # type: ignore[no-untyped-def]
        chatterbox_used.append(chunk)
        return _Tensor()

    monkeypatch.setattr(REGISTRY, "_generate_english", fake_english)
    monkeypatch.setattr("api.engine.mark_pcm16", lambda pcm, sr: pcm)
    from api.state import AUDIO_CACHE

    AUDIO_CACHE.clear()
    yield types.SimpleNamespace(fake=fake, client=client, chatterbox=chatterbox_used)
    ENGINE_CHOICE.set(None)


def _tts(client, **kw):  # type: ignore[no-untyped-def]
    body = {"voice_id": "mubashir-en-us", "text": "Hello there.", **kw}
    return client.post("/v1/tts", json=body, headers=AUTH)


# ── resolve(): pure rules ──────────────────────────────────────────────────


def test_resolve_defaults_and_explicit_choice(monkeypatch) -> None:
    monkeypatch.delenv("XPLOCLONE_ENGINE_EN", raising=False)
    assert engines.resolve("en", None, urdu=False, qwen=False) == engines.chatterbox_id()
    assert engines.resolve("en", QWEN, urdu=False, qwen=True) == QWEN
    assert engines.resolve("ur", None, urdu=True, qwen=False) == "omnivoice"
    monkeypatch.setenv("XPLOCLONE_ENGINE_EN", QWEN)
    assert engines.resolve("en", None, urdu=False, qwen=True) == QWEN


@pytest.mark.parametrize(
    ("lang", "engine", "qwen_on", "code"),
    [
        ("en", "nope", True, "unknown_engine"),
        ("ur", QWEN, True, "engine_language"),  # Qwen does not speak Urdu
        ("en", "omnivoice", True, "engine_language"),
        ("en", QWEN, False, "engine_not_installed"),
    ],
)
def test_resolve_refuses_never_substitutes(
    lang: str, engine: str, qwen_on: bool, code: str
) -> None:
    with pytest.raises(engines.EngineChoiceError) as exc:
        engines.resolve(lang, engine, urdu=True, qwen=qwen_on)
    assert exc.value.code == code


def test_engine_table_is_honest() -> None:
    q = engines.ENGINES[QWEN]
    assert q.languages == ("en",)
    assert q.weights_license == "Apache-2.0" and q.commercial_use
    assert q.revision == "fd4b254389122332181a7c3db7f27e918eec64e3"
    assert engines.ENGINES["omnivoice"].commercial_use is False
    # Measured on real Qwen output 2026-12-14 (marked by the API).
    assert q.watermark == "perth-preserved"
    assert engines.ENGINES["chatterbox-turbo"].watermark == "perth-unverified"


# ── /v1/tts with an engine ─────────────────────────────────────────────────


def test_qwen_job_runs_on_qwen_only(qwen) -> None:
    r = _tts(qwen.client, engine=QWEN)
    assert r.status_code == 200, r.text
    assert r.headers["X-XploClone-Engine"] == QWEN
    # "none" only when PerTh is missing (test env); never a false claim.
    assert r.headers["X-Watermark"] in ("perth-preserved", "none")
    assert qwen.fake.calls and qwen.fake.calls[0][1] == "mubashir-en-us.wav"
    assert qwen.chatterbox == []  # Chatterbox neither loaded nor used


def test_default_english_engine_is_chatterbox(qwen) -> None:
    r = _tts(qwen.client)
    assert r.status_code == 200, r.text
    assert r.headers["X-XploClone-Engine"].startswith("chatterbox-")
    assert qwen.fake.calls == []


def test_cache_key_includes_the_engine(qwen) -> None:
    first = _tts(qwen.client)
    assert first.status_code == 200, first.text
    assert first.headers["X-Cache"] == "miss"
    r = _tts(qwen.client, engine=QWEN)
    assert r.headers["X-Cache"] == "miss"  # not Chatterbox's audio
    assert len(qwen.fake.calls) == 1
    assert _tts(qwen.client, engine=QWEN).headers["X-Cache"] == "hit"


def test_engine_not_installed_is_a_400(qwen, monkeypatch) -> None:
    monkeypatch.setattr(REGISTRY, "qwen", FakeQwen(configured=False))
    r = _tts(qwen.client, engine=QWEN)
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "engine_not_installed"


def test_engine_for_wrong_language_is_a_400(qwen) -> None:
    r = qwen.client.post(
        "/v1/tts", json={"voice_id": "mubashir-ur", "text": "سلام", "engine": QWEN}, headers=AUTH
    )
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "engine_language"


def test_presets_are_refused_for_qwen(qwen) -> None:
    r = _tts(qwen.client, engine=QWEN, preset="warm")
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "preset_not_supported"
    assert _tts(qwen.client, engine=QWEN, preset="default").status_code == 200


def test_qwen_failure_is_an_error_not_a_fallback(qwen) -> None:
    qwen.fake.fail_with = "not_enough_memory"
    r = _tts(qwen.client, engine=QWEN)
    assert r.status_code == 503
    assert "not_enough_memory" in r.text
    assert qwen.chatterbox == []  # no silent switch to Chatterbox


def test_qwen_cancel_reaches_the_service(qwen) -> None:
    from api.jobs import JOBS
    from api.routes.jobs import _propagate_cancel

    job = JOBS.create(None, "admin", "mubashir-en-us", QWEN, [5], watched=False)
    _propagate_cancel(job)
    import time

    for _ in range(50):
        if qwen.fake.cancelled:
            break
        time.sleep(0.01)
    assert qwen.fake.cancelled == [job.job_id]


def test_engines_endpoint_lists_all_with_install_state(qwen) -> None:
    r = qwen.client.get("/v1/engines", headers=AUTH)
    assert r.status_code == 200
    by_id = {e["engine_id"]: e for e in r.json()["engines"]}
    assert set(by_id) == set(engines.ENGINES)
    assert by_id[QWEN]["installed"] is True
    assert by_id[QWEN]["state"] == "not_loaded"
    assert by_id[QWEN]["measured"]["ram_gb"] > 0
    assert by_id[engines.chatterbox_id()]["default_for"] == ["en"]


def test_qwen_unload_is_admin_only(qwen) -> None:
    r = qwen.client.post("/v1/engines/qwen/unload", headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"unloaded": True}


def test_engine_table_revisions_match_the_services() -> None:
    import qwen_engine.server as qwen_server
    import urdu_engine.server as urdu_server

    assert engines.ENGINES[QWEN].revision == qwen_server.REVISION
    assert engines.ENGINES["omnivoice"].revision == urdu_server.REVISION


def test_qwen_loads_before_the_first_sentence(qwen) -> None:
    """The load (and first download) is the job's "loading" stage, not
    decoding time the sentence watchdog counts (audit 2026-12-14)."""
    r = _tts(qwen.client, engine=QWEN)
    assert r.status_code == 200, r.text
    assert qwen.fake.loads == 1
    _tts(qwen.client, engine=QWEN, text="Another one.")
    assert qwen.fake.loads == 1  # loaded: not again


def test_qwen_refusing_to_load_is_a_clear_503_and_english_stays_ready(qwen) -> None:
    qwen.fake.fail_load = "not_enough_memory"
    r = _tts(qwen.client, engine=QWEN)
    assert r.status_code == 503
    assert "not_enough_memory" in r.text and "7.2 GB" in r.text
    assert qwen.chatterbox == []
    # A failure of the optional engine does not mark English as not ready.
    health = qwen.client.get("/health").json()
    assert "failed" not in health["readiness"]["en"]["reason"].lower()
