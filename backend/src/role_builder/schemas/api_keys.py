"""Schémas des clés d'API personnelles."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from role_builder.schemas.text import require_printable


class CreateApiKeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=60),
        AfterValidator(require_printable),
    ]


class ApiKeyOut(BaseModel):
    """Une clé enregistrée. La clé elle-même n'est plus lisible."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None


class CreatedApiKey(ApiKeyOut):
    """Réponse de la création, seule occasion de lire la clé."""

    key: str
