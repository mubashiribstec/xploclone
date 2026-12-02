"""Library of generated audio + takes + ratings (2026-12-02)."""

from __future__ import annotations

from pathlib import Path

import pytest

from api.library import Library
from tests.conftest import AUTH


@pytest.fixture()
def lib(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    import api.main as main

    library = Library(tmp_path / "library", max_mb=100, max_items=100)
    monkeypatch.setattr(main, "LIBRARY", library)
    main.LIBRARY_IDS.clear()
    main.AUDIO_CACHE.clear()
    return library


def _tts(client, text: str = "Keep this one.", take: int = 1):  # type: ignore[no-untyped-def]
    body = {"voice_id": "mubashir-en-us", "text": text, "preset": "warm", "take": take}
    return client.post("/v1/tts", json=body, headers=AUTH)


def test_generation_is_kept_listed_played_rated_deleted(client, lib: Library) -> None:
    r = _tts(client)
    item_id = r.headers["X-Library-Id"]
    listed = client.get("/v1/library", headers=AUTH).json()
    assert listed["total"] == 1
    item = listed["items"][0]
    assert (item["id"], item["voice_id"], item["text"], item["preset"], item["take"]) == (
        item_id, "mubashir-en-us", "Keep this one.", "warm", 1,
    )  # fmt: skip
    audio = client.get(f"/v1/library/{item_id}/audio", headers=AUTH)
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"
    assert (
        client.patch(f"/v1/library/{item_id}", json={"rating": 1}, headers=AUTH).json()["rating"]
        == 1
    )
    summary = client.get("/v1/library/summary", headers=AUTH).json()
    assert summary["by_voice_and_preset"]["mubashir-en-us"]["warm"] == {
        "liked": 1, "disliked": 0, "total": 1,
    }  # fmt: skip
    assert client.delete(f"/v1/library/{item_id}", headers=AUTH).status_code == 200
    assert client.get(f"/v1/library/{item_id}/audio", headers=AUTH).status_code == 404


def test_takes_are_separate_items_and_a_repeat_is_a_cache_hit(client, lib: Library) -> None:
    first = _tts(client, take=1)
    second = _tts(client, take=2)
    again = _tts(client, take=1)
    assert first.headers["X-Cache"] == "miss" and second.headers["X-Cache"] == "miss"
    assert first.headers["X-Library-Id"] != second.headers["X-Library-Id"]
    assert again.headers["X-Cache"] == "hit"
    assert again.headers["X-Library-Id"] == first.headers["X-Library-Id"]  # still rateable
    assert client.get("/v1/library", headers=AUTH).json()["total"] == 2


def test_library_needs_the_api_key(client, lib: Library) -> None:
    assert client.get("/v1/library").status_code == 401
    assert client.get("/v1/library/../../etc/audio", headers=AUTH).status_code == 404


def test_oldest_go_first_but_liked_items_are_kept(tmp_path: Path) -> None:
    lib = Library(tmp_path, max_mb=100, max_items=3)
    first = lib.save(b"\x00\x00" * 100, 24000, {"voice_id": "v"})
    assert first is not None
    lib.rate(first, 1)  # liked
    ids = [lib.save(b"\x00\x00" * 100, 24000, {"voice_id": "v"}) for _ in range(4)]
    kept = [m["id"] for m in lib.list()["items"]]
    assert len(kept) == 3
    assert first in kept  # the liked one survived although it is the oldest
    assert ids[0] not in kept and ids[1] not in kept


def test_a_broken_library_never_fails_the_synthesis(client, tmp_path, monkeypatch) -> None:
    import api.main as main

    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    monkeypatch.setattr(main, "LIBRARY", Library(blocker / "library", 100, 100))
    main.AUDIO_CACHE.clear()
    r = _tts(client, text="Disk trouble should not matter.")
    assert r.status_code == 200
    assert "X-Library-Id" not in r.headers


def test_library_can_be_turned_off(client, tmp_path, monkeypatch) -> None:
    import api.main as main

    monkeypatch.setattr(main, "LIBRARY", Library(tmp_path, max_mb=0, max_items=100))
    main.AUDIO_CACHE.clear()
    r = _tts(client, text="Not kept.")
    assert r.status_code == 200 and "X-Library-Id" not in r.headers
    assert client.get("/v1/library", headers=AUTH).json()["enabled"] is False
