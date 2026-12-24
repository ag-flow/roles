"""Imitations de Deepgram et d'OpenAI, qui rendent le transcript dans leur réponse."""

from __future__ import annotations

from typing import Any

import httpx

from tests.fake_assemblyai import KEY


class FakeDeepgram:
    def __init__(self) -> None:
        self.uploaded: list[bytes] = []
        self.params: list[dict[str, str]] = []
        self.forced: httpx.Response | Exception | None = None
        self.utterances: list[dict[str, Any]] = [
            {
                "start": 0.25,
                "end": 1.5,
                "transcript": "Bonjour à tous.",
                "words": [
                    {
                        "word": "bonjour",
                        "punctuated_word": "Bonjour",
                        "start": 0.25,
                        "end": 0.9,
                        "confidence": 0.98,
                    }
                ],
            }
        ]

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        assert (request.method, request.url.path) == ("POST", "/v1/listen")
        body = await request.aread()
        if request.headers["authorization"] != f"Token {KEY}":
            return httpx.Response(401, json={"err_code": "INVALID_AUTH", "err_msg": "Invalid"})
        if isinstance(self.forced, Exception):
            raise self.forced
        if self.forced is not None:
            return self.forced
        assert int(request.headers["content-length"]) == len(body)
        self.uploaded.append(body)
        self.params.append(dict(request.url.params))
        channel = {"detected_language": "fr", "language_confidence": 0.97, "alternatives": []}
        return httpx.Response(
            200,
            json={
                "metadata": {"duration": 1800.0},
                "results": {"channels": [channel], "utterances": self.utterances},
            },
        )


class FakeOpenAI:
    def __init__(self) -> None:
        self.bodies: list[bytes] = []
        self.forced: httpx.Response | Exception | None = None
        self.text = "Bonjour à tous. Merci."

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        assert (request.method, request.url.path) == ("POST", "/v1/audio/transcriptions")
        body = await request.aread()
        if request.headers["authorization"] != f"Bearer {KEY}":
            return httpx.Response(401, json={"error": {"code": "invalid_api_key"}})
        if isinstance(self.forced, Exception):
            raise self.forced
        if self.forced is not None:
            return self.forced
        self.bodies.append(body)
        return httpx.Response(
            200,
            json={
                "language": "french",
                "duration": 1800.0,
                "text": self.text,
                "segments": [
                    {"start": 0.25, "end": 1.5, "text": " Bonjour à tous.", "avg_logprob": -0.2},
                    {"start": 1.5, "end": 2.0, "text": " Merci.", "avg_logprob": -0.3},
                ],
                "words": [
                    {"word": "Bonjour", "start": 0.25, "end": 0.9},
                    {"word": "Merci", "start": 1.5, "end": 1.9},
                ],
            },
        )
