"""DTOs Pydantic pour les routes transcription_keys."""

from __future__ import annotations

from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class TranscriptionKeyOut(BaseModel):
    id: UUID
    provider: str
    label: str | None
    status: str
    is_primary: bool
    is_fallback: bool
    workers_count: int
    rate_limit_jobs: int | None
    rate_limit_period_s: int | None
    monthly_cap_usd: float | None
    current_month_spend_usd: float
    current_balance_usd: float | None
    last_balance_check_at: datetime | None
    last_validated_at: datetime | None
    created_at: datetime


class _RateLimit(BaseModel):
    """Rythme : au plus `rate_limit_jobs` vidéos lancées par `rate_limit_period_s`."""

    rate_limit_jobs: int | None = Field(default=None, ge=1, le=1000)
    # 30 jours au plus : au-delà, la file passerait pour abandonnée.
    rate_limit_period_s: int | None = Field(default=None, ge=60, le=30 * 86400)

    @model_validator(mode="after")
    def _both_or_none(self) -> Self:
        if (self.rate_limit_jobs is None) != (self.rate_limit_period_s is None):
            raise ValueError("rate_limit_jobs et rate_limit_period_s vont ensemble")
        return self


class CreateTranscriptionKeyRequest(_RateLimit):
    """La clé référence un secret déjà saisi (/api/secrets).

    Le provider est dérivé du secret_type du secret sélectionné.
    """

    secret_id: UUID
    label: str | None = None
    workers_count: int = Field(default=1, ge=1, le=5)
    is_primary: bool = False
    is_fallback: bool = False


class UpdateTranscriptionKeyRequest(_RateLimit):
    """Un champ absent ne change rien ; un rythme à null le retire."""

    workers_count: int | None = Field(default=None, ge=1, le=5)
    is_primary: bool | None = None
    is_fallback: bool | None = None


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
