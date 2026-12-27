"""Écritures en base qu'on ne peut pas perdre : le service distant est déjà payé.

Un texte abandonné ici serait redemandé, donc payé une seconde fois.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import asyncpg
import structlog

log = structlog.get_logger(__name__)

FIRST_DELAY_S = 1.0
_MAX_DELAY_S = 30.0
# Borné : le texte n'est qu'en mémoire, et sa transcription occupe un worker.
GIVE_UP_S = 3600.0
# Tout ce qui passe sans rien corriger : base absente, qui démarre ou s'arrête,
# saturée, disque plein, interblocage.
DATABASE_DOWN = (
    OSError,
    asyncpg.InterfaceError,
    asyncpg.PostgresConnectionError,
    asyncpg.OperatorInterventionError,
    asyncpg.InsufficientResourcesError,
    asyncpg.TransactionRollbackError,
)


class PaidWorkLostError(Exception):
    """La base n'est pas revenue à temps."""


async def db_insist[T](
    write: Callable[[bool], Awaitable[T]], *, job_id: UUID, cost_usd: float | None, **context: Any
) -> T:
    """Réessaie `write` tant que la base ne répond pas ; toute autre erreur est levée.

    `write` reçoit True à partir du deuxième essai : la base a pu valider le précédent
    avant de tomber. `cost_usd` et `context` : ce qu'un abandon laissera dans les logs.
    """
    delay_s, retry = FIRST_DELAY_S, False
    try:
        async with asyncio.timeout(GIVE_UP_S):
            while True:
                try:
                    return await write(retry)
                except DATABASE_DOWN as exc:
                    # asyncpg range aussi un argument invalide parmi ses InterfaceError.
                    if isinstance(exc, ValueError):
                        raise
                    log.warning(
                        "transcriber.database_down",
                        job_id=str(job_id),
                        reason=type(exc).__name__,
                        delay_s=delay_s,
                    )
                await asyncio.sleep(delay_s)
                delay_s, retry = min(delay_s * 2, _MAX_DELAY_S), True
    except (TimeoutError, asyncio.CancelledError) as exc:
        log.error("transcriber.paid_work_lost", job_id=str(job_id), cost_usd=cost_usd, **context)
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise PaidWorkLostError("la base n'est pas revenue à temps") from exc
