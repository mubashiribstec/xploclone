"""Client for the optional English engine container (qwen_engine/server.py).

Same contract as the Urdu client (api/urdu_client.py): internal network
only, shared token, never a fallback. Differences: the model loads on the
first job ("not_loaded" is a normal, ready state), and cloning uses the
speaker embedding of the voice's reference clip (no transcript).
"""

from __future__ import annotations

import httpx

from .urdu_client import UrduEngine, UrduEngineError


class QwenEngine(UrduEngine):
    """Qwen3-TTS service. Errors are UrduEngineError (the shared remote-
    engine error); codes: cancelled, not_enough_memory, engine_failed,
    qwen_unreachable, ..."""

    def ready_to_run(self) -> tuple[bool, str]:
        state = self.state(max_age_s=0.0)
        if state in ("loaded", "not_loaded", "loading"):
            return True, state
        if state == "failed":
            # A failed load is retried by the next job; say why it failed.
            return True, str(self.last_health.get("error") or "last load failed")
        return False, state

    def synthesize_en(
        self, text: str, ref_file: str, job_id: str | None = None
    ) -> tuple[bytes, int]:
        body: dict[str, object] = {"text": text, "ref_file": ref_file}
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
            raise UrduEngineError("qwen_unreachable", f"Qwen engine unreachable: {exc}") from exc
        if r.status_code != 200:
            code, message = f"qwen_http_{r.status_code}", f"Qwen engine error {r.status_code}"
            try:
                detail = r.json().get("detail", {})
            except ValueError:
                detail = {}
            if isinstance(detail, dict):
                code = str(detail.get("code") or code)
                message = str(detail.get("message") or message)
            raise UrduEngineError(code, message)
        return r.content, int(r.headers.get("X-Sample-Rate", "0"))

    def load(self) -> None:
        """Load the model before the job's first sentence, so the job shows
        "loading" (and the sentence watchdog does not count the load or the
        first 4.3 GB download). Raises UrduEngineError with the reason."""
        try:
            r = httpx.post(
                f"{self.url}/load", headers=self._auth(), timeout=self.timeout_s, trust_env=False
            )
        except httpx.HTTPError as exc:
            raise UrduEngineError("qwen_unreachable", f"Qwen engine unreachable: {exc}") from exc
        self._cached = (0.0, "")
        if r.status_code != 200:
            try:
                detail = r.json().get("detail", {})
            except ValueError:
                detail = {}
            code = str(detail.get("code", "engine_failed")) if isinstance(detail, dict) else ""
            message = str(detail.get("message", "")) if isinstance(detail, dict) else ""
            raise UrduEngineError(code or "engine_failed", message or f"HTTP {r.status_code}")

    def unload(self) -> bool:
        try:
            r = httpx.post(
                f"{self.url}/admin/unload", headers=self._auth(), timeout=30.0, trust_env=False
            )
            self._cached = (0.0, "")
            return r.is_success
        except httpx.HTTPError:
            return False
