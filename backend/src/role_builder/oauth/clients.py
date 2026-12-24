"""Identité des applications : un document que Claude publie, à l'adresse qui lui sert d'id."""

from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

# Liste fermée. Elle borne aussi l'appel sortant ci-dessous, déclenché par une entrée
# extérieure : ouverte, elle ferait lire au serveur n'importe quelle adresse.
_CLIENT_ID = re.compile(r"https://claude\.ai/oauth/[a-z0-9-]{1,100}")
_LOCAL_HOSTS = {"localhost", "127.0.0.1"}
_MAX_BYTES = 20_000
_TIMEOUT_S = 5.0


class ClientRefusedError(Exception):
    """Application inconnue, ou identité illisible."""


class ClientDocument(BaseModel):
    """Ce qu'on retient du document ; ses autres champs sont libres (RFC 7591)."""

    model_config = ConfigDict(extra="ignore")

    client_id: str
    client_name: str
    redirect_uris: list[str]

    def accepts(self, redirect_uri: str) -> bool:
        return redirect_uri in self.redirect_uris or _without_port(redirect_uri) in (
            self.redirect_uris
        )


def is_known_client(client_id: str) -> bool:
    return _CLIENT_ID.fullmatch(client_id) is not None


def transport() -> httpx.AsyncBaseTransport:
    return httpx.AsyncHTTPTransport()


async def fetch_client(client_id: str) -> ClientDocument:
    if not is_known_client(client_id):
        raise ClientRefusedError("cette application n'est pas acceptée ici")
    try:
        async with httpx.AsyncClient(
            transport=transport(), timeout=_TIMEOUT_S, follow_redirects=False
        ) as http:
            document = ClientDocument.model_validate(json.loads(await _read(http, client_id)))
    except (httpx.HTTPError, ValidationError, ValueError) as exc:
        raise ClientRefusedError("l'identité de l'application est illisible") from exc
    if document.client_id != client_id:
        raise ClientRefusedError("l'identité de l'application ne correspond pas à son adresse")
    return document


async def _read(http: httpx.AsyncClient, url: str) -> bytes:
    body = bytearray()
    async with http.stream("GET", url) as response:
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > _MAX_BYTES:
                raise ValueError("document trop long")
    return bytes(body)


def _without_port(uri: str) -> str | None:
    """Adresse locale sans son port, que Claude Code choisit à chaque connexion.

    Pour la machine de la personne seulement, et sans rien tolérer d'autre : toute autre
    adresse se compare exactement.
    """
    try:
        url = urlsplit(uri)
        local = f"http://{url.hostname}{url.path}"
        is_plain = uri == f"http://{url.hostname}:{url.port}{url.path}"
    except ValueError:
        return None
    return local if is_plain and url.hostname in _LOCAL_HOSTS else None
