"""Studio projects, MP3, speed, preview — and the 2026-12-23 audit fixes."""

from __future__ import annotations

import io
import shutil
import wave

import pytest

from api import state
from api.audio import SAMPLE_RATE, sine_pcm16
from api.encode import change_speed
from api.engine import REGISTRY, EngineRegistry
from api.library import Library
from api.projects import ProjectStore, caption_lines
from tests.conftest import AUTH

ADMIN = {**AUTH, "X-XploClone-User": "admin", "X-XploClone-Role": "admin"}
MEMBER = {**AUTH, "X-XploClone-User": "sara", "X-XploClone-Role": "member"}
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
V = "mubashir-en-us"


@pytest.fixture()
def api(client, tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(REGISTRY, "ref_dir", tmp_path / "ref")
    (tmp_path / "ref").mkdir()
    monkeypatch.setattr(state, "LIBRARY", Library(tmp_path / "lib", 100, 100))
    monkeypatch.setattr(state, "PROJECTS", ProjectStore(tmp_path / "lib"))
    state.AUDIO_CACHE.clear()
    return client


def _say(api, text: str, **kw) -> str:  # type: ignore[no-untyped-def]
    r = api.post("/v1/tts", json={"voice_id": V, "text": text, **kw}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.headers["X-Library-Id"]


def _project(api, text: str) -> dict:  # type: ignore[no-untyped-def]
    r = api.post(
        "/v1/projects", json={"title": "My talk", "voice_id": V, "text": text}, headers=ADMIN
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_a_script_is_made_part_by_part_and_joined(api) -> None:
    p = _project(api, "First part.\n\nSecond part.")
    url = f"/v1/projects/{p['id']}"
    assert [b["text"] for b in p["blocks"]] == ["First part.", "Second part."]
    a, b = (x["id"] for x in p["blocks"])
    lib = _say(api, "First part.")
    api.post(f"{url}/blocks/{a}/audio", json={"library_id": lib}, headers=ADMIN)
    # One part missing: refused, naming it — never a file with a hole.
    r = api.get(f"{url}/export", headers=ADMIN)
    assert r.status_code == 409 and "paragraph 2" in r.json()["detail"]["message"]
    api.post(
        f"{url}/blocks/{b}/audio", json={"library_id": _say(api, "Second part.")}, headers=ADMIN
    )
    api.patch(url, json={"gap_ms": 1000}, headers=ADMIN)
    r = api.get(f"{url}/export", headers=ADMIN)
    assert r.status_code == 200 and 'filename="my-talk.wav"' in r.headers["content-disposition"]
    with wave.open(io.BytesIO(r.content)) as w:
        assert w.getnframes() / w.getframerate() == pytest.approx(0.1 + 1.0 + 0.1, abs=0.01)
    srt = api.get(f"{url}/export?format=srt", headers=ADMIN).text
    assert "00:00:00,000 --> 00:00:00,100\nFirst part." in srt
    assert "00:00:01,100 --> 00:00:01,200\nSecond part." in srt
    # The Library item may go; the project keeps its copy.
    api.delete(f"/v1/library/{lib}", headers=ADMIN)
    assert api.get(f"{url}/blocks/{a}/audio", headers=ADMIN).status_code == 200
    listed = api.get("/v1/projects", headers=ADMIN).json()["projects"][0]
    assert (listed["blocks"], listed["ready"]) == (2, 2)


def test_editing_a_part_makes_only_that_part_stale(api) -> None:
    p = _project(api, "One.\n\nTwo.")
    url = f"/v1/projects/{p['id']}"
    for b in p["blocks"]:
        api.post(
            f"{url}/blocks/{b['id']}/audio",
            json={"library_id": _say(api, b["text"])},
            headers=ADMIN,
        )
    blocks = [{"id": b["id"], "text": b["text"]} for b in p["blocks"]]
    blocks[1]["text"] = "Two, changed."
    out = api.patch(url, json={"blocks": [blocks[1], blocks[0]]}, headers=ADMIN).json()
    assert [(b["text"], b["stale"]) for b in out["blocks"]] == [
        ("Two, changed.", True),
        ("One.", False),
    ]
    assert api.get(f"{url}/export", headers=ADMIN).status_code == 409


def test_projects_are_private_and_need_your_own_voice(api) -> None:
    p = _project(api, "Mine.")
    r = api.post("/v1/users", json={"username": "sara", "password": "long-password"}, headers=ADMIN)
    assert r.status_code == 201
    assert api.get(f"/v1/projects/{p['id']}", headers=MEMBER).status_code == 404
    assert api.get("/v1/projects", headers=MEMBER).json() == {"projects": []}
    r = api.post("/v1/projects", json={"voice_id": V, "text": "x"}, headers=MEMBER)
    assert r.status_code == 403
    assert api.get("/v1/projects/../../etc", headers=ADMIN).status_code == 404
    assert api.get("/v1/projects").status_code == 401


def test_caption_lines_are_short_and_have_no_tags() -> None:
    lines = caption_lines("Hello [laugh] there. " + "A fairly long sentence, with clauses, " * 6)
    assert lines[0] == "Hello there." and all(len(x) <= 84 for x in lines)


@needs_ffmpeg
def test_mp3_from_tts_and_library(api) -> None:
    r = api.post("/v1/tts", json={"voice_id": V, "text": "Hi.", "format": "mp3"}, headers=ADMIN)
    assert r.headers["content-type"] == "audio/mpeg" and r.content[:3] == b"ID3"
    r = api.get(f"/v1/library/{r.headers['X-Library-Id']}/audio?format=mp3", headers=ADMIN)
    assert r.headers["content-type"] == "audio/mpeg" and r.content[:3] == b"ID3"


@needs_ffmpeg
def test_speed_changes_the_length_not_the_pause(monkeypatch) -> None:
    from api.prosody import resolve_prosody

    pcm = sine_pcm16(2.0)
    assert len(change_speed(pcm, SAMPLE_RATE, 1.25)) / len(pcm) == pytest.approx(0.8, abs=0.03)
    reg = EngineRegistry()
    monkeypatch.setattr(reg, "_speak", lambda v, t, p: sine_pcm16(2.0))
    out = reg.synthesize_one(V, "Hi.\x001000", resolve_prosody(speed=1.25))
    assert len(out) / 2 / SAMPLE_RATE == pytest.approx(1.6 + 1.0, abs=0.06)


def test_speed_out_of_the_measured_range_is_refused(api) -> None:
    r = api.post("/v1/tts", json={"voice_id": V, "text": "Hi.", "speed": 2}, headers=ADMIN)
    assert r.status_code == 422


def test_preview_says_what_will_be_read_and_generates_nothing(api) -> None:
    api.put("/v1/pronunciation", json={"en": [{"word": "CV", "say": "see vee"}]}, headers=ADMIN)
    r = api.post(
        "/v1/text/preview",
        json={"voice_id": V, "text": "Your CV costs $5. [pause 1s] OK"},
        headers=ADMIN,
    )
    assert r.json()["parts"] == [
        {"text": "Your see vee costs five dollars.", "pause_s": 1.0},
        {"text": "OK.", "pause_s": 0.0},
    ]
    assert state.LIBRARY.list()["total"] == 0


# ── Audit 2026-12-23 ───────────────────────────────────────────────────────


def test_new_recording_never_serves_audio_of_the_old_one(api, tmp_path, monkeypatch) -> None:
    """A job that began BEFORE the recording changed used to put the old voice
    in the cache after the change had cleared it."""
    ref = tmp_path / "ref" / f"{V}.wav"
    ref.write_bytes(b"old")
    real = REGISTRY.synthesize

    def changes_midway(voice_id, chunks, prosody=None):  # type: ignore[no-untyped-def]
        out = real(voice_id, chunks, prosody)
        ref.write_bytes(b"new recording")
        state.AUDIO_CACHE.clear()  # what a changed recording does
        return out

    monkeypatch.setattr(REGISTRY, "synthesize", changes_midway)
    _say(api, "Same words.")
    monkeypatch.setattr(REGISTRY, "synthesize", real)
    r = api.post("/v1/tts", json={"voice_id": V, "text": "Same words."}, headers=ADMIN)
    assert r.headers["X-Cache"] == "miss"


def test_deleting_a_voice_stops_its_job_and_keeps_nothing(api, monkeypatch) -> None:
    from api.jobs import JOBS
    from api.routes.tts import TTSRequest, _save_to_library
    from api.routes.voices import remove_voice_files

    job = JOBS.create(None, "admin", "gone-en-us", "chatterbox-nano", [5], watched=False)
    remove_voice_files("gone-en-us")
    assert job.cancel.is_set() and job.cancel_reason == "voice_deleted"
    from api.prosody import DEFAULT_PROSODY

    late = _save_to_library(
        TTSRequest(voice_id="gone-en-us", text="x"), DEFAULT_PROSODY, sine_pcm16(0.1), 1.0, "k"
    )
    assert late is None and state.LIBRARY.list()["total"] == 0


def test_without_a_key_nothing_is_learned_about_voices(api) -> None:
    from api.metrics import METRICS

    for voice in ("sara-en-us", 'x"} 1\nfake', V):
        r = api.post("/v1/tts", json={"voice_id": voice, "text": "Hi."})
        assert r.status_code == 401
    assert "fake" not in METRICS.render_prometheus()


def test_library_search_and_fresh_ratings(api) -> None:
    a = _say(api, "Dinner is at eight.")
    _say(api, "Breakfast is late.")
    api.patch(f"/v1/library/{a}", json={"rating": 1}, headers=ADMIN)
    get = lambda q: api.get(f"/v1/library?{q}", headers=ADMIN).json()  # noqa: E731
    assert [i["id"] for i in get("q=EIGHT dinner")["items"]] == [a]
    assert [i["rating"] for i in get("rating=1")["items"]] == [1]
    assert get("q=lunch")["total"] == 0
