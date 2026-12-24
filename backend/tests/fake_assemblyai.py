"""Imitation d'AssemblyAI au niveau HTTP, d'après sa documentation."""

from __future__ import annotations

from typing import Any

import httpx

KEY = "cle-assemblyai-de-test"
SENTENCES = [
    {
        "text": "Bonjour à tous.",
        "start": 250,
        "end": 1500,
        "words": [{"text": "Bonjour", "start": 250, "end": 900, "confidence": 0.98}],
    }
]


class FakeAssemblyAI:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.uploaded: list[bytes] = []
        self.requests: list[dict[str, Any]] = []
        self.polls_before_done = 1
        self.sentences: list[dict[str, Any]] = SENTENCES
        # Réponse imposée à un appel, par « MÉTHODE chemin ».
        self.forced: dict[str, httpx.Response | Exception] = {}
        self.error: str | None = None
        self.model = "assemblyai-stt-3-7"

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        call = f"{request.method} {request.url.path}"
        self.calls.append(call)
        body = await request.aread()
        if request.headers["authorization"] != KEY:
            return httpx.Response(401, json={"error": "Authentication error"})
        forced = self.forced.get(call)
        if isinstance(forced, Exception):
            raise forced
        if forced is not None:
            return forced
        if call == "POST /v2/upload":
            assert int(request.headers["content-length"]) == len(body)
            self.uploaded.append(body)
            return httpx.Response(200, json={"upload_url": "https://cdn.test/a"})
        if call == "POST /v2/transcript":
            self.requests.append(httpx.Response(200, content=body).json())
            return httpx.Response(200, json={"id": "t1", "status": "queued"})
        if call.endswith("/sentences"):
            return httpx.Response(200, json={"sentences": self.sentences})
        return httpx.Response(200, json=self._transcript())

    def _transcript(self) -> dict[str, Any]:
        if self.error is not None:
            return {"id": "t1", "status": "error", "error": self.error}
        if self.polls_before_done > 0:
            self.polls_before_done -= 1
            return {"id": "t1", "status": "processing"}
        return {
            "id": "t1",
            "status": "completed",
            "speech_model_used": self.model,
            "language_code": "fr",
            "language_confidence": 0.97,
            "audio_duration": 1800,
        }
