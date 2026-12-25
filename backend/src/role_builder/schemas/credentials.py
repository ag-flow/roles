"""Schémas Pydantic pour les endpoints credentials (comptes réseaux sociaux)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class UserCredentialOut(BaseModel):
    id: UUID
    platform: str
    label: str | None
    # Son nom à défaut de libellé (« Compte 2 ») ; il ne change pas quand un autre est révoqué.
    number: int
    status: str
    last_validated_at: datetime | None
    expires_at: datetime | None
    created_at: datetime
    rate_limit_jobs: int | None = None
    rate_limit_period_s: int | None = None
    paused_until: datetime | None = None
    # Depuis l'ajout du compte. Une vidéo privée ou supprimée n'est pas une erreur du compte.
    calls_count: int = 0
    failed_count: int = 0


class CreateCredentialRequest(BaseModel):
    """Le credential référence un secret cookies déjà saisi (/api/secrets).

    La plateforme est dérivée du secret_type ('youtube-cookies' → 'youtube').
    """

    secret_id: UUID
    label: str | None = None


class TestCredentialResponse(BaseModel):
    status: str
    last_validated_at: datetime | None
    error: str | None = None
