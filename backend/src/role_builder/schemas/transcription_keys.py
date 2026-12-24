"""DTOs Pydantic pour les routes transcription_keys."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from role_builder.schemas.rate_limit import RateLimit


class TranscriptionKeyOut(BaseModel):
    id: UUID
    provider: str
    label: str | None
    status: str
    priority: int
    workers_count: int
    rate_limit_jobs: int | None
    rate_limit_period_s: int | None
    monthly_cap_usd: float | None
    current_month_spend_usd: float
    current_balance_usd: float | None
    last_balance_check_at: datetime | None
    last_validated_at: datetime | None
    created_at: datetime


class CreateTranscriptionKeyRequest(RateLimit):
    """La clé référence un secret déjà saisi (/api/secrets).

    Le provider est dérivé du secret_type du secret sélectionné.
    """

    model_config = ConfigDict(extra="forbid")

    secret_id: UUID
    label: str | None = None
    workers_count: int = Field(default=1, ge=1, le=5)


class UpdateTranscriptionKeyRequest(RateLimit):
    """Un champ absent ne change rien ; un rythme à null le retire."""

    model_config = ConfigDict(extra="forbid")

    workers_count: int | None = Field(default=None, ge=1, le=5)


class SetOrderRequest(BaseModel):
    """Toutes les clés de la personne, la première à utiliser en tête."""

    model_config = ConfigDict(extra="forbid")

    key_ids: list[UUID] = Field(min_length=1, max_length=100)


class UpdateQuotaRequest(BaseModel):
    monthly_cap_usd: float | None = Field(default=None, ge=0)


class TestKeyResponse(BaseModel):
    status: str
    last_validated_at: datetime | None
    balance_usd: float | None
    error: str | None = None


class UsageResponse(BaseModel):
    current_month_spend_usd: float
    monthly_cap_usd: float | None
    pct_used: float | None
    last_balance_check_at: datetime | None
    current_balance_usd: float | None
