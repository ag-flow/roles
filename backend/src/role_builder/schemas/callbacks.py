"""Rappel d'un client à la fin d'un travail (cadrage V3, décisions 4 et 5)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
)

from role_builder.schemas.text import require_printable

CallbackStatus = Literal["waiting", "pending", "sent", "abandoned"]

JOB_ID_MARK = "{id}"
SIGNATURE_HEADER = "X-Roles-Signature"
TIMESTAMP_HEADER = "X-Roles-Timestamp"

_MAX_HEADERS = 20
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,100}")
# Sans retour à la ligne : il ajouterait un header, ou une seconde requête, à l'appel.
_HEADER_VALUE = re.compile(r"[\x20-\x7e]{0,4000}")
# Ils décrivent un corps, et l'appel n'en a pas ; les deux derniers sont posés par `roles`.
_RESERVED = {
    "content-length",
    "transfer-encoding",
    SIGNATURE_HEADER.lower(),
    TIMESTAMP_HEADER.lower(),
}


def fill_url(url: str, job_id: UUID) -> str:
    return url.replace(JOB_ID_MARK, str(job_id))


def _callable_address(value: str) -> str:
    # La forme seulement. Le réseau privé est accepté VOLONTAIREMENT (décision de
    # l'architecte, 2026-12-27) : le client répond de l'adresse qu'il donne.
    try:
        sample = fill_url(value, UUID(int=0))
        parts = urlsplit(sample)
        valid = parts.scheme in ("http", "https") and bool(parts.hostname) and parts.port != 0
        httpx.URL(sample)
    except (ValueError, httpx.InvalidURL) as exc:
        raise ValueError("adresse de rappel invalide") from exc
    if not valid:
        raise ValueError("l'adresse de rappel doit commencer par https:// ou http://")
    return value


def _sendable_headers(headers: dict[str, SecretStr]) -> dict[str, SecretStr]:
    for name, value in headers.items():
        if not _HEADER_NAME.fullmatch(name):
            raise ValueError("nom de header invalide")
        if name.lower() in _RESERVED:
            raise ValueError(f"header réservé : {name}")
        if not _HEADER_VALUE.fullmatch(value.get_secret_value()):
            raise ValueError(f"valeur invalide pour le header {name}")
    return headers


class CallbackRequest(BaseModel):
    """Adresse à appeler, sans contenu, quand le travail entier est terminé."""

    # Une erreur de validation finit dans des journaux : elle ne doit pas citer la valeur.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    url: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
        AfterValidator(require_printable),
        AfterValidator(_callable_address),
        Field(description="Adresse http(s) appelée en POST ; `{id}` y devient l'id du travail"),
    ]
    headers: Annotated[
        dict[str, SecretStr],
        Field(max_length=_MAX_HEADERS, description="Headers à renvoyer tels quels"),
        AfterValidator(_sendable_headers),
    ] = {}
    hmac_secret: Annotated[
        SecretStr | None,
        Field(description="Secret avec lequel signer l'appel (HMAC-SHA256)"),
    ] = Field(default=None, min_length=1, max_length=1000)


class JobCallback(BaseModel):
    """Où en est le rappel. Ni l'adresse, ni les headers, ni le secret n'en font partie."""

    model_config = ConfigDict(extra="forbid")

    status: CallbackStatus
    attempts: int
    next_attempt_at: datetime | None
    last_error: str | None
