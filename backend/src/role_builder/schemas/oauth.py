"""Échanges de l'écran d'accord et de la liste des applications autorisées."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class AccessRequestOut(BaseModel):
    """Ce que la personne doit lire avant de répondre.

    Des hôtes, et non le nom que l'application se donne : seuls les hôtes sont vérifiés.
    """

    client_host: str
    redirect_host: str
    username: str


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool


class DecisionOut(BaseModel):
    redirect_to: str


class ConnectedAppOut(BaseModel):
    id: UUID
    client_name: str
    client_id: str
    created_at: datetime
    last_used_at: datetime | None
