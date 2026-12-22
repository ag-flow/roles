"""Cycle de vie des partitions de `transcription_results`.

Création à l'avance et suppression à l'expiration : le worker de transcription
ne fait qu'écrire, il n'a pas à connaître le découpage de la table.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import asyncpg
import structlog

from role_builder.config import settings
from role_builder.db_helpers.transcription_results import (
    db_drop_results_before,
    db_ensure_partition,
)

log = structlog.get_logger(__name__)

# Une semaine d'avance : le job quotidien peut manquer plusieurs passages avant
# que les écritures ne retombent dans la partition par défaut.
PARTITION_DAYS_AHEAD = 7


def retention_cutoff(now: datetime) -> datetime:
    """Instant avant lequel un résultat est expiré."""
    return now - timedelta(days=settings.result_retention_days)


async def ensure_partitions(
    *, today: date, days_ahead: int = PARTITION_DAYS_AHEAD, pool: asyncpg.Pool
) -> int:
    """Crée les partitions manquantes de `today` à `today + days_ahead`."""
    created = 0
    for offset in range(days_ahead + 1):
        created += await db_ensure_partition(today + timedelta(days=offset), pool=pool)
    if created:
        log.info("result_retention.partitions_created", created=created)
    return created


async def purge_expired_results(*, now: datetime, pool: asyncpg.Pool) -> int:
    """Supprime les partitions au-delà de la rétention, rend leur nombre."""
    dropped = await db_drop_results_before(retention_cutoff(now), pool=pool)
    if dropped:
        log.info(
            "result_retention.partitions_dropped",
            dropped=dropped,
            retention_days=settings.result_retention_days,
        )
    return dropped
