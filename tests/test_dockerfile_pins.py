"""Dockerfile.cpu repeats the dependency pins (it installs CPU torch first and
does not use uv.lock). These tests stop the two lists drifting apart
(audit P2, 2026-12-03)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UV_IMAGE = re.compile(r"COPY --from=ghcr\.io/astral-sh/uv:([\w.]+)(@sha256:[0-9a-f]{64})? ")


def _pyproject_pins() -> dict[str, str]:
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    pins = {}
    for dep in deps:
        name = re.split(r"[=@\[ ]", dep, maxsplit=1)[0].strip()
        pins[name] = dep
    return pins


def _dockerfile_cpu_pins() -> dict[str, str]:
    text = (ROOT / "Dockerfile.cpu").read_text()
    quoted = re.findall(r'"([A-Za-z0-9_.\-\[\]]+(?:==| @ )[^"]+)"', text)
    return {re.split(r"[=@\[ ]", q, maxsplit=1)[0].strip(): q for q in quoted}


def test_cpu_image_pins_match_pyproject() -> None:
    project, cpu = _pyproject_pins(), _dockerfile_cpu_pins()
    for name, spec in cpu.items():
        if name in {"torch", "torchaudio"}:
            # CPU wheels: same version, +cpu instead of +cu130.
            assert spec.replace("+cpu", "+cu130") == project[name], name
        elif name == "resemble-perth":
            continue  # checked against uv.lock below
        else:
            assert name in project, f"{name} pinned in Dockerfile.cpu but not in pyproject"
            assert spec == project[name], f"{name}: {spec!r} != {project[name]!r}"


def test_cpu_image_perth_commit_matches_uv_lock() -> None:
    lock = (ROOT / "uv.lock").read_text()
    locked = re.search(
        r'name = "resemble-perth"\n.*\nsource = \{ git = "[^#]+#([0-9a-f]{40})"', lock
    )
    assert locked, "resemble-perth not found in uv.lock"
    assert f"Perth.git@{locked.group(1)}" in _dockerfile_cpu_pins()["resemble-perth"]


def test_every_dockerfile_pins_the_same_uv_image_by_digest() -> None:
    seen = set()
    for dockerfile in ROOT.glob("Dockerfile.*"):
        for tag, digest in UV_IMAGE.findall(dockerfile.read_text()):
            assert digest, f"{dockerfile.name}: uv image pinned by tag only (tags are mutable)"
            seen.add((tag, digest))
    assert len(seen) == 1, seen


def test_web_image_ships_its_runtime_config() -> None:
    """next start reads next.config.ts at runtime; without it the proxy's
    default 10 MB body limit silently truncated voice uploads (2026-12-03)."""
    web = (ROOT / "Dockerfile.web").read_text()
    runner = web[web.index("AS runner") :]
    assert "/app/next.config.ts ./next.config.ts" in runner
    # Above the largest upload that passes through proxy.ts (a 40 MB take);
    # this used to pin 26 MB, the value that cut longer uploads (2026-12-23).
    config = (ROOT / "web/next.config.ts").read_text()
    limit = re.search(r'proxyClientMaxBodySize: "(\d+)mb"', config)
    assert limit and int(limit.group(1)) > 40
