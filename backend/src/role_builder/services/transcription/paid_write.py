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
# Une connexion morte sans le dire ferait attendre sa réponse sans fin.
ATTEMPT_S = 30.0
# Borné : le texte n'est qu'en mémoire, et sa transcription occupe un worker.
GIVE_UP_S = 3600.0
# Classes SQLSTATE où réessayer donnerait la même réponse : donnée, contrainte ou requête
# refusée. Les autres (base qui démarre, saturée, en lecture seule, disque…) peuvent passer,
# et les tenir à tort pour définitives jetterait un texte payé.
_FINAL_SQLSTATES = ("0A", "21", "22", "23", "42", "44", "54", "P0")

# Reçoit une connexion en transaction, et True à partir du deuxième essai : la base a pu
# valider le précédent avant de tomber. L'écriture doit alors ne rien compter de nouveau.
type Write[T] = Callable[[asyncpg.Connection, bool], Awaitable[T]]


class PaidWorkLostError(Exception):
    """La base n'est pas revenue à temps."""


def may_pass(error: Exception) -> bool:
    """Vrai si la même écriture peut réussir plus tard."""
    if isinstance(error, asyncpg.PostgresError):
        return not str(error.sqlstate or "").startswith(_FINAL_SQLSTATES)
    # asyncpg range aussi un argument invalide parmi ses InterfaceError.
    return isinstance(
        error, (OSError, asyncpg.InterfaceError, asyncpg.InternalClientError)
    ) and not isinstance(error, ValueError)


async def db_once[T](write: Write[T], *, pool: asyncpg.Pool, retry: bool = False) -> T:
    """Joue `write` dans une transaction, en `ATTEMPT_S` au plus."""
    async with asyncio.timeout(ATTEMPT_S), pool.acquire() as conn:
        try:
            transaction = conn.transaction()
            await transaction.start()
            result = await write(conn, retry)
            await transaction.commit()
        except BaseException:
            # Et non un ROLLBACK, qui attendrait lui aussi la réponse d'une connexion morte.
            conn.terminate()
            raise
    return result


async def db_insist[T](
    write: Write[T], *, pool: asyncpg.Pool, job_id: UUID, cost_usd: float | None, **context: Any
) -> T:
    """Réessaie `write` tant que la base ne répond pas ; toute autre erreur est levée.

    `cost_usd` et `context` : ce qu'un abandon laissera dans les logs.
    """
    delay_s, retry = FIRST_DELAY_S, False
    try:
        async with asyncio.timeout(GIVE_UP_S):
            while True:
                try:
                    return await db_once(write, pool=pool, retry=retry)
                except Exception as exc:
                    if not may_pass(exc):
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
