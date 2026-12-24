"""DTOs Pydantic pour les routes transcription_keys."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from role_builder.schemas.rate_limit import RateLimit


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


class CreateTranscriptionKeyRequest(RateLimit):
    """La clé référence un secret déjà saisi (/api/secrets).

    Le provider est dérivé du secret_type du secret sélectionné.
    """

    secret_id: UUID
    label: str | None = None
    workers_count: int = Field(default=1, ge=1, le=5)
    is_primary: bool = False
    is_fallback: bool = False


class UpdateTranscriptionKeyRequest(RateLimit):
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
