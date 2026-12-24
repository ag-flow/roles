"""Rythme : au plus `rate_limit_jobs` vidéos lancées par `rate_limit_period_s`."""

from __future__ import annotations

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

RateLimitJobs = Annotated[int, Field(ge=1, le=1000)]
# 30 jours au plus : au-delà, la file passerait pour abandonnée.
RateLimitPeriod = Annotated[int, Field(ge=60, le=30 * 86400)]


class RateLimit(BaseModel):
    """Les deux champs vont ensemble ; tous deux nuls : pas de limite."""

    rate_limit_jobs: RateLimitJobs | None = None
    rate_limit_period_s: RateLimitPeriod | None = None

    @model_validator(mode="after")
    def _both_or_none(self) -> Self:
        if (self.rate_limit_jobs is None) != (self.rate_limit_period_s is None):
            raise ValueError("rate_limit_jobs et rate_limit_period_s vont ensemble")
        return self


class SetRateLimit(RateLimit):
    """Réglage seul : les deux champs sont exigés, deux nuls retirent la limite."""

    model_config = ConfigDict(extra="forbid")

    # Sans valeur par défaut : une demande vide retirerait la limite par mégarde.
    rate_limit_jobs: RateLimitJobs | None
    rate_limit_period_s: RateLimitPeriod | None
