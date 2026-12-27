"""Destination d'un rappel : la chiffrer, la relire, l'appeler."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import datetime
from uuid import UUID

import httpx

from role_builder.schemas.callbacks import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    CallbackRequest,
    fill_url,
)
from role_builder.services.secret_cipher import SecretDecryptError, cipher_from_settings

TIMEOUT_S = 10.0


class CallbackError(Exception):
    """Appel sans 200. Le message est montré au client : jamais l'adresse ni un header."""


def seal(target: CallbackRequest) -> bytes:
    secret = target.hmac_secret
    return cipher_from_settings().encrypt(
        json.dumps(
            {
                "url": target.url,
                "headers": {k: v.get_secret_value() for k, v in target.headers.items()},
                "hmac_secret": secret.get_secret_value() if secret else None,
            }
        )
    )


def unseal(sealed: bytes) -> CallbackRequest:
    try:
        return CallbackRequest.model_validate_json(cipher_from_settings().decrypt(sealed))
    except (SecretDecryptError, ValueError):
        # `from None` : une erreur de validation porte la valeur, donc le secret.
        raise CallbackError("destination illisible (clé de chiffrement changée ?)") from None


def sign(secret: str, *, timestamp: str, url: str) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.{url}".encode(), hashlib.sha256)
    return f"sha256={digest.hexdigest()}"


async def call(target: CallbackRequest, *, job_id: UUID, now: datetime) -> None:
    """Appelle le client une fois ; lève `CallbackError` pour toute réponse autre que 200."""
    url = fill_url(target.url, job_id)
    headers = {"User-Agent": "roles"}
    headers |= {name: value.get_secret_value() for name, value in target.headers.items()}
    if target.hmac_secret is not None:
        timestamp = str(int(now.timestamp()))
        headers[TIMESTAMP_HEADER] = timestamp
        headers[SIGNATURE_HEADER] = sign(
            target.hmac_secret.get_secret_value(), timestamp=timestamp, url=url
        )
    try:
        status = await _post(url, headers)
    except (TimeoutError, httpx.TimeoutException):
        raise CallbackError(f"pas de réponse en {TIMEOUT_S:.0f} s") from None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        # Le type seul : le message de httpx peut citer l'adresse.
        raise CallbackError(f"appel impossible ({type(exc).__name__})") from None
    if status != 200:
        raise CallbackError(f"réponse HTTP {status}")


async def _post(url: str, headers: dict[str, str]) -> int:
    # Un client HTTP par appel : partagé, il renverrait à l'un les cookies reçus pour l'autre.
    # Sans redirection : headers et signature partiraient vers une adresse que personne n'a donnée.
    async with (
        # Durée totale : celles de httpx repartent à chaque octet reçu.
        asyncio.timeout(TIMEOUT_S),
        httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False) as client,
        # Le corps n'est jamais lu : seul le code compte, et sa taille n'est pas bornée.
        client.stream("POST", url, headers=headers, content=b"") as response,
    ):
        return response.status_code
