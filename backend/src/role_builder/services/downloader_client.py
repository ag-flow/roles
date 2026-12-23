"""Client du téléchargeur (docker/downloader), contrat : docs/specs/03-scrapers.md."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from role_builder.config import settings

# Le téléchargeur donne signe de vie toutes les 20 s : trois silences de suite
# et il est tenu pour mort, même si la connexion reste ouverte.
_READ_TIMEOUT_S = 60.0
# Reprises de connexion espacées, environ 8 s en tout : le temps d'un
# redémarrage du service pendant un déploiement.
_CONNECT_RETRIES = 5


class DownloaderError(Exception):
    """Le téléchargeur n'a pas pu mener la tâche à son terme."""


def _transport() -> httpx.AsyncBaseTransport:
    return httpx.AsyncHTTPTransport(retries=_CONNECT_RETRIES)


async def run_task(payload: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
    """Soumet une tâche et rend ses événements, `_exit` en dernier."""
    timeout = httpx.Timeout(10.0, read=_READ_TIMEOUT_S)
    try:
        async with (
            httpx.AsyncClient(
                base_url=settings.downloader_url, transport=_transport(), timeout=timeout
            ) as client,
            client.stream("POST", "/tasks", json=payload) as response,
        ):
            if response.status_code != httpx.codes.OK:
                await response.aread()
                raise DownloaderError(_refusal(response))
            async for line in response.aiter_lines():
                event = json.loads(line)
                yield event
                if event["type"] == "_exit":
                    return
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise DownloaderError("téléchargeur injoignable") from exc
    except httpx.TransportError as exc:
        raise DownloaderError(f"téléchargement interrompu ({type(exc).__name__})") from exc
    raise DownloaderError("téléchargement interrompu avant la fin")


def _refusal(response: httpx.Response) -> str:
    if response.status_code == httpx.codes.UNPROCESSABLE_ENTITY:
        reasons = [error["msg"] for error in response.json()["detail"]]
        return f"demande refusée par le téléchargeur : {' ; '.join(reasons)}"
    return f"téléchargeur en erreur (HTTP {response.status_code})"
