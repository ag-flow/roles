"""Appels faits avec un compte de réseau social (`account_calls`).

Ils portent son rythme, son tour dans l'alternance et sa mise de côté.
"""

from __future__ import annotations

from uuid import UUID

import asyncpg

# Échecs de suite après lesquels un compte est mis de côté : bloqué par la
# plateforme, il ferait échouer une à une toutes les vidéos en attente. Passé ce
# délai il est réessayé, et remis de côté au premier nouvel échec.
MAX_FAILURES = 3
_PAUSE_S = 3600

# État de chaque compte actif. `free_at` : heure à laquelle il peut resservir,
# rythme et mise de côté réunis.
ACCOUNTS = f"""
    SELECT a.*, COALESCE(GREATEST(a.rate_free_at, a.paused_until), '-infinity') AS free_at
    FROM (
        SELECT c.id, c.user_id, c.platform, c.created_at,
               (SELECT max(called_at) FROM account_calls WHERE credentials_id = c.id)
                   AS last_call_at,
               -- La N-ième prise la plus récente libère la suivante une période plus tard.
               (SELECT called_at FROM account_calls WHERE credentials_id = c.id
                 ORDER BY called_at DESC OFFSET c.rate_limit_jobs - 1 LIMIT 1)
                   + c.rate_limit_period_s * interval '1 second' AS rate_free_at,
               (SELECT CASE WHEN count(*) = {MAX_FAILURES} AND bool_and(last.failed)
                            THEN max(last.called_at) + interval '{_PAUSE_S} seconds' END
                  FROM (SELECT called_at, failed FROM account_calls
                         WHERE credentials_id = c.id AND failed IS NOT NULL AND NOT lifted
                         ORDER BY called_at DESC LIMIT {MAX_FAILURES}) last) AS paused_until
        FROM user_credentials c
        WHERE c.status = 'active'
    ) a
"""


async def db_record_call(job_id: UUID, account_id: UUID, *, conn: asyncpg.Connection) -> None:
    """Note que ce compte sert à ce job : c'est ensuite le tour des autres."""
    await conn.execute(
        "INSERT INTO account_calls (credentials_id, scraping_job_id) VALUES ($1, $2)",
        account_id,
        job_id,
    )


async def db_record_outcome(job_id: UUID, *, failed: bool, pool: asyncpg.Pool) -> None:
    """Note le résultat du dernier appel d'un job ; sans effet sans compte."""
    await pool.execute(
        "UPDATE account_calls SET failed = $2 "
        "WHERE id = (SELECT max(id) FROM account_calls WHERE scraping_job_id = $1)",
        job_id,
        failed,
    )


async def db_lift_pauses(job_id: UUID, *, conn: asyncpg.Connection) -> None:
    """Oublie les échecs des comptes d'une personne qui relance un travail.

    Elle demande un nouvel essai maintenant : la faire attendre une heure de plus
    laisserait croire que sa relance n'a rien fait. Ils restent dans le nombre
    d'erreurs du compte.
    """
    await conn.execute(
        """
        UPDATE account_calls a SET lifted = true
        FROM user_credentials c, acquisition_requests r
        JOIN sources s ON s.id = r.source_id
        WHERE a.failed AND NOT a.lifted AND c.id = a.credentials_id AND r.id = $1
          AND c.user_id = r.user_id AND c.platform = s.platform
        """,
        job_id,
    )


async def db_forget_last_call(job_id: UUID, *, conn: asyncpg.Connection) -> None:
    """Retire le dernier appel d'un job, qui n'a finalement pas eu lieu."""
    await conn.execute(
        "DELETE FROM account_calls "
        "WHERE id = (SELECT max(id) FROM account_calls WHERE scraping_job_id = $1)",
        job_id,
    )


async def db_forget_account(job_id: UUID, *, pool: asyncpg.Pool) -> None:
    """Note que ce job s'est fait sans le compte qui lui était attribué."""
    await pool.execute("UPDATE scraping_jobs SET credentials_id = NULL WHERE id = $1", job_id)
