"""Multiple voices, member logins and the Record page (2026-12-03).

The owner asked for voices for the people testing XploClone with him. The
safety rules are tested here, not only documented: a voice is used only by
its owner (the admin included), a new voice needs its spoken consent take,
members see only their own voices and library, and deleting a login removes
its voices.
"""

from __future__ import annotations

import io
import shutil
import wave

import numpy as np
import pytest

from api.engine import REGISTRY
from tests.conftest import AUTH

ADMIN = {**AUTH, "X-XploClone-Role": "admin"}
PASSWORD = "correct horse battery"
needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg"
)


def member(name: str) -> dict[str, str]:
    return {**AUTH, "X-XploClone-Role": "member", "X-XploClone-User": name}


def speech_like_wav(seconds: float, sr: int = 48_000) -> bytes:
    """A voiced, syllable-shaped tone (passes the quality checks)."""
    t = np.arange(int(sr * seconds)) / sr
    env = 0.5 + 0.5 * np.sin(2 * np.pi * 4 * t)
    sig = 0.3 * env * (np.sin(2 * np.pi * 140 * t) + 0.5 * np.sin(2 * np.pi * 280 * t))
    pcm = (sig * 32767 * 0.8).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


@pytest.fixture()
def ref_dir(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    d = tmp_path / "reference"
    d.mkdir()
    monkeypatch.setattr(REGISTRY, "ref_dir", d)
    return d


@pytest.fixture()
def ali(client, ref_dir):  # type: ignore[no-untyped-def]
    r = client.post("/v1/users", json={"username": "ali", "password": PASSWORD}, headers=ADMIN)
    assert r.status_code == 201, r.text
    return member("ali")


def test_admin_creates_a_login_and_the_password_is_checked(client, ali) -> None:
    ok = client.post(
        "/v1/auth/verify", json={"username": "ali", "password": PASSWORD}, headers=AUTH
    )
    assert ok.status_code == 200 and ok.json() == {"username": "ali", "role": "member"}
    bad = client.post(
        "/v1/auth/verify", json={"username": "ali", "password": "x" * 12}, headers=AUTH
    )
    assert bad.status_code == 401
    assert client.get("/v1/users", headers=ali).status_code == 403  # members cannot list logins
    users = client.get("/v1/users", headers=ADMIN).json()["users"]
    assert [u["username"] for u in users] == ["ali"]
    assert "hash" not in users[0] and "salt" not in users[0]


def test_weak_password_and_reserved_names_are_refused(client, ref_dir) -> None:
    r = client.post("/v1/users", json={"username": "bob", "password": "short"}, headers=ADMIN)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "weak_password"
    r = client.post("/v1/users", json={"username": "admin", "password": PASSWORD}, headers=ADMIN)
    assert r.json()["detail"]["code"] == "invalid_username"


def test_member_voice_is_private_and_needs_consent(client, ali) -> None:
    r = client.post("/v1/voices", json={"person": "Ali Khan", "variant": "en-us"}, headers=ali)
    assert r.status_code == 201, r.text
    voice = r.json()
    assert voice["voice_id"] == "alikhan-en-us" and voice["status"] == "needs_consent"

    # The member sees only their voice; the admin sees only theirs.
    mine = [v["voice_id"] for v in client.get("/v1/voices", headers=ali).json()["voices"]]
    assert mine == ["alikhan-en-us"]
    admin_ids = [v["voice_id"] for v in client.get("/v1/voices", headers=ADMIN).json()["voices"]]
    assert "alikhan-en-us" not in admin_ids and "mubashir-en-us" in admin_ids
    # Public list (no key) still shows only the owner's built-in voices.
    public = [v["voice_id"] for v in client.get("/v1/voices").json()["voices"]]
    assert public == ["mubashir-en-us", "mubashir-en-gb", "mubashir-ur"]

    body = {"voice_id": "alikhan-en-us", "text": "Hello.", "format": "wav"}
    r = client.post("/v1/tts", json=body, headers=ali)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "consent_required"


def test_nobody_else_can_use_a_voice_not_even_the_admin(client, ali) -> None:
    client.post("/v1/voices", json={"person": "Ali Khan", "variant": "en-us"}, headers=ali)
    body = {"voice_id": "alikhan-en-us", "text": "Hello.", "format": "wav"}
    for who in (ADMIN, AUTH):  # web admin, and an integration with the owner's key
        r = client.post("/v1/tts", json=body, headers=who)
        assert r.status_code == 403 and r.json()["detail"]["code"] == "not_your_voice"
        assert client.get("/v1/voices/alikhan-en-us/prompts", headers=who).status_code == 403
    # ...and a member cannot use the owner's voices.
    r = client.post("/v1/tts", json={**body, "voice_id": "mubashir-en-us"}, headers=ali)
    assert r.status_code == 403
    # The owner's own voice still works for the owner.
    assert (
        client.post(
            "/v1/tts", json={**body, "voice_id": "mubashir-en-us"}, headers=ADMIN
        ).status_code
        == 200
    )


def test_unknown_or_deleted_member_has_no_access(client, ali) -> None:
    r = client.get("/v1/library", headers=member("ghost"))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "unknown_user"


def test_prompts_start_with_consent_and_cover_the_script(client, ali) -> None:
    client.post("/v1/voices", json={"person": "Ali Khan", "variant": "ur"}, headers=ali)
    data = client.get("/v1/voices/alikhan-ur/prompts", headers=ali).json()
    first = data["prompts"][0]
    assert first["consent"] and "Ali Khan" in first["text"] and first["roman"]
    ids = [p["id"] for p in data["prompts"]]
    assert "ur-I56" in ids and "ur-H42" in ids  # coverage + minimal pairs
    assert data["summary"]["prompts_recorded"] == 0


@needs_ffmpeg
def test_consent_take_unlocks_the_voice_and_takes_become_the_reference(
    client, ali, ref_dir
) -> None:
    client.post("/v1/voices", json={"person": "Ali Khan", "variant": "en-us"}, headers=ali)
    rec = {**ali, "X-Own-Voice-Confirmed": "true", "Content-Type": "audio/wav"}
    # Other prompts are refused until consent is recorded.
    r = client.put(
        "/v1/voices/alikhan-en-us/takes/en-us-A01", content=speech_like_wav(3), headers=rec
    )
    assert r.status_code == 403 and r.json()["detail"]["code"] == "consent_required"
    r = client.put(
        "/v1/voices/alikhan-en-us/takes/en-us-consent", content=speech_like_wav(6), headers=rec
    )
    assert r.status_code == 200, r.text
    assert r.json()["take"]["warnings"] == []
    for pid in ("en-us-A01", "en-us-A02", "en-us-A03", "en-us-A04"):
        r = client.put(
            f"/v1/voices/alikhan-en-us/takes/{pid}", content=speech_like_wav(3.5), headers=rec
        )
        assert r.status_code == 200, r.text
    # A silent take gets a plain-language warning.
    silent = speech_like_wav(2)[:44] + b"\0" * 192_000
    r = client.put("/v1/voices/alikhan-en-us/takes/en-us-A05", content=silent, headers=rec)
    assert any("silence" in w for w in r.json()["take"]["warnings"])

    r = client.post("/v1/voices/alikhan-en-us/takes/use-as-reference", headers=ali)
    assert r.status_code == 200, r.text
    assert len(r.json()["takes_used"]) == 4  # the warned take is left out
    assert (ref_dir / "alikhan-en-us.wav").is_file()

    z = client.get("/v1/voices/alikhan-en-us/takes/export", headers=ali)
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    import zipfile

    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert "metadata.csv" in names and "wavs/en-us-A01.wav" in names
    # The admin cannot export a member's recordings.
    assert client.get("/v1/voices/alikhan-en-us/takes/export", headers=ADMIN).status_code == 403


def test_deleting_a_login_removes_its_voices(client, ali, ref_dir) -> None:
    client.post("/v1/voices", json={"person": "Ali Khan", "variant": "en-gb"}, headers=ali)
    (ref_dir / "alikhan-en-gb").mkdir(exist_ok=True)
    (ref_dir / "alikhan-en-gb" / "x.txt").write_text("x")
    r = client.delete("/v1/users/ali", headers=ADMIN)
    assert r.status_code == 200 and r.json()["voices_deleted"] == ["alikhan-en-gb"]
    assert not (ref_dir / "alikhan-en-gb").exists()
    assert client.get("/v1/voices", headers=ali).status_code == 403


def test_builtin_voices_cannot_be_deleted(client, ref_dir) -> None:
    r = client.delete("/v1/voices/mubashir-en-us", headers=ADMIN)
    assert r.status_code == 403
