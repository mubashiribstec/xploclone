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
        self.last_health: dict[str, object] = {}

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
                data = r.json()
                state = str(data.get("engine_state", "unreachable"))
                self.last_health = data if isinstance(data, dict) else {}
        except (httpx.HTTPError, ValueError):
            state = "unreachable"
        if state == "unreachable":
            self.last_health = {}
        self._cached = (time.monotonic(), state)
        return state

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    def synthesize(
        self,
        text: str,
        ref_text: str,
        ref_file: str = URDU_REF_FILE,
        job_id: str | None = None,
    ) -> tuple[bytes, int]:
        """PCM16 mono bytes + sample rate. Raises UrduEngineError
        (code "cancelled" when the job was cancelled in the service)."""
        body: dict[str, object] = {"text": text, "ref_file": ref_file, "ref_text": ref_text}
        if job_id:
            body["job_id"] = job_id
        try:
            r = httpx.post(
                f"{self.url}/synthesize",
                json=body,
                headers=self._auth(),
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

    def cancel(self, job_id: str) -> bool:
        """Ask the service to stop this job's generation (inside the model)."""
        try:
            r = httpx.post(
                f"{self.url}/jobs/{job_id}/cancel",
                headers=self._auth(),
                timeout=5.0,
                trust_env=False,
            )
            return r.is_success
        except httpx.HTTPError:
            return False

    def progress(self, job_id: str) -> dict[str, object] | None:
        """Decoding progress of a running job, or None."""
        try:
            r = httpx.get(
                f"{self.url}/jobs/{job_id}", headers=self._auth(), timeout=2.0, trust_env=False
            )
            data = r.json() if r.is_success else None
            return data if isinstance(data, dict) else None
        except (httpx.HTTPError, ValueError):
            return None

    def restart(self) -> bool:
        """Ask the service to restart itself (it exits; Docker starts it
        again — same container, no Docker socket needed)."""
        try:
            r = httpx.post(
                f"{self.url}/admin/restart", headers=self._auth(), timeout=5.0, trust_env=False
            )
            self._cached = (0.0, "")
            return r.is_success
        except httpx.HTTPError:
            return False
