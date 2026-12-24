"""OpenAI, transcription de fichiers (https://developers.openai.com/api/docs/guides/speech-to-text).

`whisper-1` est le seul modèle d'OpenAI qui date chaque phrase et chaque mot ;
OpenAI l'arrête le 26 février 2027 et son remplaçant, `gpt-transcribe`, ne rend
que du texte. Passé cette date, la clé est écartée et le service suivant prend
le relais.

Le transcript n'existe que dans la réponse : interrompue, une demande est refaite
et payée une seconde fois.
"""

from __future__ import annotations

import asyncio
import contextlib
import tempfile
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from role_builder.services.transcription import http
from role_builder.services.transcription.errors import (
    KeyExhaustedError,
    KeyRefusedError,
    ProviderError,
    ProviderUnavailableError,
    TranscriptionFailedError,
)
from role_builder.services.transcription.whisper_languages import CODES

NAME = "openai-whisper"
BASE_URL = "https://api.openai.com"
_MODEL = "whisper-1"
MAX_USD_PER_HOUR = 0.36
# OpenAI refuse un fichier de plus de 25 Mo ; le reste du formulaire compte aussi.
MAX_BYTES = 24_000_000
# Une heure de notre audio (32 kbit/s) pèse 14 Mo.
PIECE_S = 3600
# Reste de découpage d'une seconde ou moins : OpenAI refuse un son trop court, et
# toute la vidéo échouerait après avoir été payée.
_MIN_PIECE_BYTES = 4000
# Attentes entre les essais d'un morceau qui suit d'autres morceaux déjà payés.
RETRY_DELAYS_S = (5.0, 30.0)
_READ_TIMEOUT_S = 900.0
# OpenAI répond 429 aussi bien à un excès de vitesse qu'à un compte sans crédit.
_OUT_OF_CREDIT = frozenset(
    {
        "insufficient_quota",
        "billing_not_active",
        "credit_balance_exhausted",
        "api_key_spend_limit_exceeded",
        "project_spend_limit_exceeded",
        "organization_spend_limit_exceeded",
        "organization_usage_limit_exceeded",
    }
)


async def transcribe(
    audio: Path,
    *,
    api_key: str,
    language: str | None,
    provider_job_id: str | None,
    on_started: Callable[[str | None], Awaitable[None]],
) -> dict[str, Any]:
    """Rend le transcript au format pivot ; `provider_job_id` ne sert pas ici."""
    answers: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as folder:
        size = (await asyncio.to_thread(audio.stat)).st_size
        pieces = [audio] if size <= MAX_BYTES else await _split(audio, Path(folder))
        async with httpx.AsyncClient(
            base_url=BASE_URL,
            headers={"authorization": f"Bearer {api_key}"},
            transport=http.transport(),
            timeout=httpx.Timeout(30.0, read=_READ_TIMEOUT_S, write=120.0),
        ) as client:
            try:
                for piece in pieces:
                    # Seul le premier échoue sans attendre : rien n'est encore payé.
                    delays = RETRY_DELAYS_S if answers else ()
                    answers.append(await _ask_again(client, piece, language, delays))
                    if len(answers) == 1:
                        await on_started(None)
                return _pivot(answers)
            except ProviderError as exc:
                exc.billed_usd = cost_usd({"duration_s": _duration(answers)})
                raise


def cost_usd(content: dict[str, Any]) -> float:
    return float(content["duration_s"]) / 3600 * MAX_USD_PER_HOUR


def _duration(answers: list[dict[str, Any]]) -> float:
    return sum(float(answer["duration"]) for answer in answers)


async def _split(audio: Path, folder: Path) -> list[Path]:
    process = await asyncio.create_subprocess_exec(
        *("ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(audio)),
        *("-f", "segment", "-segment_time", str(PIECE_S), "-c", "copy"),
        str(folder / "%03d.mp3"),
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await process.communicate()
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    if process.returncode != 0:
        reason = stderr.decode(errors="replace").strip()[-200:]
        raise TranscriptionFailedError(f"audio impossible à découper : {reason}")
    return await asyncio.to_thread(_pieces, folder)


def _pieces(folder: Path) -> list[Path]:
    return [path for path in sorted(folder.iterdir()) if path.stat().st_size >= _MIN_PIECE_BYTES]


async def _ask_again(
    client: httpx.AsyncClient, audio: Path, language: str | None, delays: tuple[float, ...]
) -> dict[str, Any]:
    for delay_s in delays:
        try:
            return await _ask(client, audio, language)
        except ProviderUnavailableError:
            await asyncio.sleep(delay_s)
    return await _ask(client, audio, language)


async def _ask(client: httpx.AsyncClient, audio: Path, language: str | None) -> dict[str, Any]:
    form: dict[str, Any] = {
        "model": _MODEL,
        "response_format": "verbose_json",
        "timestamp_granularities[]": ["segment", "word"],
    }
    if language:
        form["language"] = language
    content = await asyncio.to_thread(audio.read_bytes)
    try:
        response = await client.post(
            "/v1/audio/transcriptions",
            data=form,
            files={"file": ("audio.mp3", content, "audio/mpeg")},
        )
    except httpx.HTTPError as exc:
        # Le type seul : le texte d'une erreur d'en-tête contiendrait la clé.
        raise ProviderUnavailableError(f"OpenAI injoignable ({type(exc).__name__})") from None
    return _body(response)


def _body(response: httpx.Response) -> dict[str, Any]:
    if response.is_success:
        return dict(response.json())
    status = response.status_code
    error = _error(response)
    if status == httpx.codes.UNAUTHORIZED:
        raise KeyRefusedError("clé refusée par OpenAI")
    if error.get("code") in _OUT_OF_CREDIT or status == httpx.codes.PAYMENT_REQUIRED:
        raise KeyExhaustedError("plus de crédit chez OpenAI")
    if status == httpx.codes.NOT_FOUND:
        # Modèle retiré, ou interdit à cette clé : les autres vidéos auraient le même sort.
        raise KeyRefusedError(f"OpenAI ne propose plus {_MODEL} à cette clé")
    # 403 n'accuse pas la clé : l'écarter à tort arrêterait tout jusqu'à une action manuelle.
    passing = (httpx.codes.TOO_MANY_REQUESTS, httpx.codes.FORBIDDEN)
    if status in passing or response.is_server_error:
        raise ProviderUnavailableError(f"OpenAI indisponible (HTTP {status})")
    raise TranscriptionFailedError(
        f"refusé par OpenAI : {error.get('message') or f'HTTP {status}'}"
    )


def _error(response: httpx.Response) -> dict[str, Any]:
    try:
        error = response.json()["error"]
    except (ValueError, KeyError, TypeError):
        return {}
    return error if isinstance(error, dict) else {}


def _pivot(answers: list[dict[str, Any]]) -> dict[str, Any]:
    """Format pivot (docs/specs/04-transcription.md), les morceaux mis bout à bout."""
    if not any(answer["text"].strip() for answer in answers):
        raise TranscriptionFailedError("aucune parole détectée dans cette vidéo")
    segments: list[dict[str, Any]] = []
    offset = 0.0
    for answer in answers:
        segments += _segments(answer, offset)
        offset += float(answer["duration"])
    spoken = answers[0].get("language") or ""
    return {
        "schema_version": "1.0",
        "provider": NAME,
        "model": _MODEL,
        "language": CODES.get(spoken.lower(), spoken),
        "language_confidence": None,
        "duration_s": _duration(answers),
        "segments": [{"id": index, **segment} for index, segment in enumerate(segments)],
        "metadata": {"transcribed_at": datetime.now(UTC).isoformat()},
    }


def _segments(answer: dict[str, Any], offset: float) -> list[dict[str, Any]]:
    segments = [
        {
            "start": segment["start"] + offset,
            "end": segment["end"] + offset,
            "text": segment["text"].strip(),
            "avg_logprob": segment.get("avg_logprob"),
            "words": [],
        }
        for segment in answer.get("segments") or []
    ]
    # OpenAI rend les mots à part : chacun va au dernier segment déjà commencé.
    current = 0
    for word in answer.get("words") or [] if segments else []:
        start = word["start"] + offset
        while current + 1 < len(segments) and segments[current + 1]["start"] <= start:
            current += 1
        segments[current]["words"].append(
            {
                "word": word["word"],
                "start": start,
                "end": word["end"] + offset,
                "probability": None,
            }
        )
    return segments
