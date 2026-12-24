"""AssemblyAI, transcription de fichiers (https://www.assemblyai.com/docs)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from role_builder.services.transcription.errors import (
    KeyExhaustedError,
    KeyRefusedError,
    ProviderJobLostError,
    ProviderUnavailableError,
    TranscriptionFailedError,
)

NAME = "assemblyai"
BASE_URL = "https://api.assemblyai.com"
# Le second ne sert que pour les langues que le premier ne connaît pas.
_MODELS = ["assemblyai-stt-3-7", "universal-2"]
_USD_PER_HOUR = {"assemblyai-stt-3-7": 0.21, "universal-2": 0.15}
# AssemblyAI admet 60 lectures par minute et par demande.
POLL_INTERVAL_S = 4.0
_DEADLINE_S = 3 * 3600.0
_CHUNK = 1024 * 1024
_SERVER_ERRORS = ("internal server error", "server error")


def _transport() -> httpx.AsyncBaseTransport:
    return httpx.AsyncHTTPTransport(retries=2)


async def transcribe(
    audio: Path,
    *,
    api_key: str,
    language: str | None,
    provider_job_id: str | None,
    on_started: Callable[[str], Awaitable[None]],
) -> dict[str, Any]:
    """Rend le transcript au format pivot.

    `provider_job_id` : demande déjà faite, donc déjà payée, à reprendre.
    """
    async with httpx.AsyncClient(
        base_url=BASE_URL,
        headers={"authorization": api_key},
        transport=_transport(),
        timeout=httpx.Timeout(30.0, read=120.0, write=120.0),
    ) as client:
        try:
            if provider_job_id is None:
                provider_job_id = await _start(client, audio, language)
                await on_started(provider_job_id)
            transcript = await _wait(client, provider_job_id)
            sentences = _body(await client.get(f"/v2/transcript/{provider_job_id}/sentences"))
        except httpx.HTTPError as exc:
            # Le type seul : le texte d'une erreur d'en-tête contiendrait la clé.
            raise ProviderUnavailableError(
                f"AssemblyAI injoignable ({type(exc).__name__})"
            ) from None
    return _pivot(transcript, sentences["sentences"])


MAX_USD_PER_HOUR = max(_USD_PER_HOUR.values())


def cost_usd(content: dict[str, Any]) -> float:
    # Modèle inconnu : le tarif le plus haut, pour ne pas dépasser un plafond.
    rate = _USD_PER_HOUR.get(content["model"], MAX_USD_PER_HOUR)
    return float(content["duration_s"]) / 3600 * rate


async def _start(client: httpx.AsyncClient, audio: Path, language: str | None) -> str:
    size = (await asyncio.to_thread(audio.stat)).st_size
    uploaded = _body(
        await client.post(
            "/v2/upload",
            content=_chunks(audio),
            headers={"content-length": str(size), "content-type": "application/octet-stream"},
        )
    )
    request: dict[str, Any] = {"audio_url": uploaded["upload_url"], "speech_models": _MODELS}
    request |= {"language_code": language} if language else {"language_detection": True}
    return str(_body(await client.post("/v2/transcript", json=request))["id"])


async def _chunks(audio: Path) -> AsyncIterator[bytes]:
    with await asyncio.to_thread(audio.open, "rb") as file:
        while chunk := await asyncio.to_thread(file.read, _CHUNK):
            yield chunk


async def _wait(client: httpx.AsyncClient, provider_job_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + _DEADLINE_S
    while time.monotonic() < deadline:
        response = await client.get(f"/v2/transcript/{provider_job_id}")
        if response.status_code == httpx.codes.NOT_FOUND:
            raise ProviderJobLostError("demande introuvable chez AssemblyAI")
        transcript = _body(response)
        if transcript["status"] == "completed":
            return transcript
        if transcript["status"] == "error":
            raise _failure(str(transcript.get("error") or "raison inconnue"))
        await asyncio.sleep(POLL_INTERVAL_S)
    # La demande reste valable, et sera facturée : elle est relue plus tard.
    raise ProviderUnavailableError("AssemblyAI n'a pas répondu dans les temps")


def _failure(reason: str) -> Exception:
    lowered = reason.lower()
    if lowered.startswith(_SERVER_ERRORS):
        return ProviderJobLostError("panne chez AssemblyAI")
    if "no spoken audio" in lowered:
        return TranscriptionFailedError("aucune parole détectée dans cette vidéo")
    return TranscriptionFailedError(f"refusé par AssemblyAI : {reason}")


def _body(response: httpx.Response) -> dict[str, Any]:
    if response.is_success:
        return dict(response.json())
    status = response.status_code
    reason = _reason(response)
    if status == httpx.codes.UNAUTHORIZED:
        raise KeyRefusedError("clé refusée par AssemblyAI")
    # Un compte à découvert répond 400, comme une demande invalide : seul le
    # texte les distingue.
    if status == httpx.codes.PAYMENT_REQUIRED or "account balance" in reason.lower():
        raise KeyExhaustedError("plus de crédit chez AssemblyAI")
    # 403 n'accuse pas la clé : l'écarter à tort arrêterait tout jusqu'à une action manuelle.
    passing = (httpx.codes.TOO_MANY_REQUESTS, httpx.codes.FORBIDDEN)
    if status in passing or response.is_server_error:
        raise ProviderUnavailableError(f"AssemblyAI indisponible (HTTP {status})")
    raise TranscriptionFailedError(f"refusé par AssemblyAI : {reason or f'HTTP {status}'}")


def _reason(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"])
    except (ValueError, KeyError, TypeError):
        return ""


def _pivot(transcript: dict[str, Any], sentences: list[dict[str, Any]]) -> dict[str, Any]:
    """Format pivot (docs/specs/04-transcription.md) ; AssemblyAI compte en millisecondes."""
    return {
        "schema_version": "1.0",
        "provider": NAME,
        "model": transcript.get("speech_model_used") or "inconnu",
        "language": transcript.get("language_code") or "",
        "language_confidence": transcript.get("language_confidence"),
        "duration_s": transcript.get("audio_duration") or 0,
        "segments": [
            {
                "id": index,
                "start": sentence["start"] / 1000,
                "end": sentence["end"] / 1000,
                "text": sentence["text"],
                "avg_logprob": None,
                "words": [
                    {
                        "word": word["text"],
                        "start": word["start"] / 1000,
                        "end": word["end"] / 1000,
                        "probability": word.get("confidence"),
                    }
                    for word in sentence["words"]
                ],
            }
            for index, sentence in enumerate(sentences)
        ],
        "metadata": {"transcribed_at": datetime.now(UTC).isoformat()},
    }
