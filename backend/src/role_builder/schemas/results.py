"""Schéma du résultat d'une transcription, commun au REST et au MCP."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ItemResult(BaseModel):
    """État d'une vidéo soumise et, quand il est disponible, son transcript."""

    model_config = ConfigDict(extra="forbid")

    item_id: UUID
    status: Literal["in_progress", "succeeded", "failed", "duplicate"]
    # Pivot rendu tel que stocké, sans le modéliser ici : il porte son propre
    # `schema_version`, et le figer obligerait à livrer le backend à chaque
    # champ ajouté par le worker.
    result: dict[str, Any] | None = None
    error: str | None = None
    # Pour un doublon : la vidéo gardée à sa place, à lire à la place de celle-ci. None si
    # son travail a été purgé.
    duplicate_of: UUID | None = None
    created_at: datetime | None = None
    expires_at: datetime | None = None
