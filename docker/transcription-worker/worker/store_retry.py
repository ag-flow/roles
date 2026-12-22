"""Écriture du transcript en base, réessayée tant que la base est injoignable."""
from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

import asyncpg
import structlog

from worker.db import store_result

log = structlog.get_logger(__name__)

# Environ deux minutes au total : de quoi couvrir un redémarrage de PostgreSQL
# (chaque déploiement en provoque un, alors que les workers continuent).
_STORE_RETRY_DELAYS_S: tuple[float, ...] = (1, 2, 4, 8, 16, 32, 64)

# Uniquement des pertes de connexion : une donnée refusée le serait à nouveau.
_CONNECTION_ERRORS: tuple[type[Exception], ...] = (
    OSError,
    asyncpg.PostgresConnectionError,
    asyncpg.InterfaceError,
    asyncpg.AdminShutdownError,
    asyncpg.CrashShutdownError,
    asyncpg.CannotConnectNowError,
)


async def store_with_retry(job_id: UUID, **result: Any) -> bool:
    """`store_result`, réessayé tant que la base est injoignable.

    La transcription est déjà payée : l'abandonner à la première coupure
    obligerait à la repayer.
    """
    for delay_s in _STORE_RETRY_DELAYS_S:
        try:
            return await store_result(job_id, **result)
        except _CONNECTION_ERRORS as exc:
            log.warning(
                "transcription_result_store_retry",
                job_id=str(job_id), delay_s=delay_s, error=type(exc).__name__,
            )
            await asyncio.sleep(delay_s)
    return await store_result(job_id, **result)
