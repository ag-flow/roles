"""Appels faits avec un compte de réseau social (`account_calls`) : ils portent son rythme."""

from __future__ import annotations

from uuid import UUID

import asyncpg


async def db_record_call(job_id: UUID, source_id: UUID, *, conn: asyncpg.Connection) -> None:
    """Note l'appel ; sans effet pour une source sans compte.

    Le compte qui servira est celui de la source : une relance a pu en changer
    depuis la création du job.
    """
    await conn.execute(
        """
        INSERT INTO account_calls (credentials_id, scraping_job_id)
        SELECT s.credentials_id, $1 FROM sources s
        WHERE s.id = $2 AND s.credentials_id IS NOT NULL
        """,
        job_id,
        source_id,
    )


async def db_forget_last_call(job_id: UUID, *, conn: asyncpg.Connection) -> None:
    """Retire le dernier appel d'un job, qui n'a finalement pas eu lieu."""
    await conn.execute(
        "DELETE FROM account_calls "
        "WHERE id = (SELECT max(id) FROM account_calls WHERE scraping_job_id = $1)",
        job_id,
    )
