"""Client for the Urdu engine container (urdu_engine/server.py, OmniVoice).

The API never synthesises Urdu itself and never substitutes another voice:
if the Urdu engine is off, loading, failed or unreachable, mubashir-ur is a
503 with the reason. Internal Compose network only (trust_env=False: an
operator's HTTP proxy settings must not reroute this internal call).
"""

from __future__ import annotations

import time

import httpx

URDU_REF_FILE = "mubashir-ur.wav"  # the owner's built-in Urdu voice (default)
URDU_TRANSCRIPT_FILE = "mubashir-ur.txt"


class UrduEngineError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class UrduEngine:
    def __init__(self, url: str, timeout_s: float, token: str = "") -> None:
        self.url = url
        self.timeout_s = timeout_s
        self._token = token  # shared secret with the Urdu container; never logged
        self._cached: tuple[float, str] = (0.0, "")

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def state(self, max_age_s: float = 3.0) -> str:
        """not_configured | loading | loaded | failed | not_loaded | unreachable."""
        if not self.url:
            return "not_configured"
        checked_at, state = self._cached
        if state and time.monotonic() - checked_at < max_age_s:
            return state
        try:
            r = httpx.get(f"{self.url}/health", timeout=2.0, trust_env=False)
            state = "unreachable"
            if r.is_success:
                state = str(r.json().get("engine_state", "unreachable"))
        except (httpx.HTTPError, ValueError):
            state = "unreachable"
        self._cached = (time.monotonic(), state)
        return state

    def synthesize(
        self, text: str, ref_text: str, ref_file: str = URDU_REF_FILE
    ) -> tuple[bytes, int]:
        """PCM16 mono bytes + sample rate. Raises UrduEngineError."""
        try:
            r = httpx.post(
                f"{self.url}/synthesize",
                json={"text": text, "ref_file": ref_file, "ref_text": ref_text},
                headers={"Authorization": f"Bearer {self._token}"} if self._token else {},
                timeout=self.timeout_s,
                trust_env=False,
            )
        except httpx.HTTPError as exc:
            raise UrduEngineError("urdu_unreachable", f"Urdu engine unreachable: {exc}") from exc
        if r.status_code != 200:
            try:
                detail = r.json().get("detail", {})
            except ValueError:
                detail = {}
            code = ""
            if isinstance(detail, dict):
                code = str(detail.get("code", f"urdu_http_{r.status_code}"))
            raise UrduEngineError(code or "urdu_error", f"Urdu engine error {r.status_code}")
        return r.content, int(r.headers.get("X-Sample-Rate", "0"))
