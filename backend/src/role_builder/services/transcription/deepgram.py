"""Deepgram, transcription de fichiers (https://developers.deepgram.com/docs).

Le transcript n'existe que dans la réponse : interrompue, une demande est refaite
et payée une seconde fois.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from role_builder.services.transcription import http
from role_builder.services.transcription.errors import (
    KeyExhaustedError,
    KeyRefusedError,
    ProviderUnavailableError,
    TranscriptionFailedError,
)

NAME = "deepgram"
BASE_URL = "https://api.deepgram.com"
_MODEL = "nova-3"
# 0,0052 $ la minute : le tarif multilingue, le plus haut des deux, pour ne pas
# dépasser un plafond.
MAX_USD_PER_HOUR = 0.312
# Deepgram abandonne de lui-même au bout de 10 minutes.
_READ_TIMEOUT_S = 660.0


async def transcribe(
    audio: Path,
    *,
    api_key: str,
    language: str | None,
    provider_job_id: str | None,
    on_started: Callable[[str | None], Awaitable[None]],
) -> dict[str, Any]:
    """Rend le transcript au format pivot ; `provider_job_id` ne sert pas ici."""
    size = (await asyncio.to_thread(audio.stat)).st_size
    params = {"model": _MODEL, "smart_format": "true", "utterances": "true"}
    params |= {"language": language} if language else {"detect_language": "true"}
    async with httpx.AsyncClient(
        base_url=BASE_URL,
        headers={"authorization": f"Token {api_key}"},
        transport=http.transport(),
        timeout=httpx.Timeout(30.0, read=_READ_TIMEOUT_S, write=120.0),
    ) as client:
        try:
            response = await client.post(
                "/v1/listen",
                params=params,
                content=http.chunks(audio),
                headers={"content-length": str(size), "content-type": "audio/mpeg"},
            )
        except httpx.HTTPError as exc:
            # Le type seul : le texte d'une erreur d'en-tête contiendrait la clé.
            raise ProviderUnavailableError(f"Deepgram injoignable ({type(exc).__name__})") from None
    answer = _body(response)
    await on_started(None)
    try:
        return _pivot(answer, language)
    except TranscriptionFailedError as exc:
        exc.billed_usd = cost_usd({"duration_s": answer["metadata"]["duration"]})
        raise


def cost_usd(content: dict[str, Any]) -> float:
    return float(content["duration_s"]) / 3600 * MAX_USD_PER_HOUR


def _body(response: httpx.Response) -> dict[str, Any]:
    if response.is_success:
        return dict(response.json())
    status = response.status_code
    if status == httpx.codes.UNAUTHORIZED:
        raise KeyRefusedError("clé refusée par Deepgram")
    if status == httpx.codes.PAYMENT_REQUIRED:
        raise KeyExhaustedError("plus de crédit chez Deepgram")
    # 403 n'accuse pas la clé : l'écarter à tort arrêterait tout jusqu'à une action manuelle.
    passing = (httpx.codes.TOO_MANY_REQUESTS, httpx.codes.FORBIDDEN)
    if status in passing or response.is_server_error:
        raise ProviderUnavailableError(f"Deepgram indisponible (HTTP {status})")
    raise TranscriptionFailedError(f"refusé par Deepgram : {_reason(response)}")


def _reason(response: httpx.Response) -> str:
    try:
        return str(response.json()["err_msg"])
    except (ValueError, KeyError, TypeError):
        return f"HTTP {response.status_code}"


def _pivot(answer: dict[str, Any], language: str | None) -> dict[str, Any]:
    """Format pivot (docs/specs/04-transcription.md)."""
    utterances = answer["results"].get("utterances") or []
    if not utterances:
        raise TranscriptionFailedError("aucune parole détectée dans cette vidéo")
    channel = answer["results"]["channels"][0]
    return {
        "schema_version": "1.0",
        "provider": NAME,
        "model": _MODEL,
        "language": channel.get("detected_language") or language or "",
        "language_confidence": channel.get("language_confidence"),
        "duration_s": answer["metadata"]["duration"],
        "segments": [
            {
                "id": index,
                "start": utterance["start"],
                "end": utterance["end"],
                "text": utterance["transcript"],
                "avg_logprob": None,
                "words": [
                    {
                        "word": word.get("punctuated_word") or word["word"],
                        "start": word["start"],
                        "end": word["end"],
                        "probability": word.get("confidence"),
                    }
                    for word in utterance["words"]
                ],
            }
            for index, utterance in enumerate(utterances)
        ],
        "metadata": {"transcribed_at": datetime.now(UTC).isoformat()},
    }
