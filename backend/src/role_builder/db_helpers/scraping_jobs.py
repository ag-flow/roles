"""CRUD asyncpg pour la table `scraping_jobs` (cf. migration 0005).

`claim_next_pending_job` exécute en une seule transaction :
1. SELECT ... FOR UPDATE SKIP LOCKED : la vidéo, et le compte dont c'est le tour ;
2. UPDATE status='claimed', puis note de l'appel.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg

from role_builder.db import db_connection
from role_builder.db_helpers.account_calls import ACCOUNTS, db_forget_last_call, db_record_call
from role_builder.db_helpers.source_items import VIDEO_ORDER

# Chaînes qui attendent la fin d'une chaîne plus ancienne de la même personne, sur la
# même plateforme. Une vidéo seule n'attend pas et ne fait pas attendre : derrière une
# grosse chaîne, elle patienterait des heures.
WAITING_CHAINS = """
    SELECT r.source_id
    FROM acquisition_requests r
    JOIN sources s ON s.id = r.source_id
    WHERE EXISTS (SELECT 1 FROM source_items i WHERE i.source_id = r.source_id OFFSET 1)
      AND EXISTS (SELECT 1 FROM scraping_jobs j
                   WHERE j.source_id = r.source_id AND j.command = 'download'
                     AND j.status = 'pending')
      -- Une vidéo relancée à part passe comme une vidéo seule. Prise, sa chaîne attend.
      AND NOT EXISTS (SELECT 1 FROM scraping_jobs j
                       WHERE j.source_id = r.source_id AND j.command = 'download'
                         AND j.status = 'pending' AND j.priority > 0)
      AND EXISTS (
          SELECT 1 FROM acquisition_requests e
          JOIN sources es ON es.id = e.source_id
          WHERE e.user_id = r.user_id AND es.platform = s.platform
            AND (e.created_at, e.id) < (r.created_at, r.id)
            -- Une recherche sans tâche vivante n'aboutira pas : elle bloquerait à jamais.
            AND ((e.status = 'discovering' AND EXISTS (
                SELECT 1 FROM scraping_jobs j
                WHERE j.source_id = e.source_id AND j.command = 'discover'
                  AND j.status IN ('pending', 'claimed', 'processing'))) OR (
                EXISTS (SELECT 1 FROM source_items i WHERE i.source_id = e.source_id OFFSET 1)
                AND EXISTS (SELECT 1 FROM scraping_jobs j
                             WHERE j.source_id = e.source_id AND j.command = 'download'
                               AND j.status = 'pending' AND j.priority = 0))))
"""

# Audios d'une même personne en attente de transcription, au-delà desquels ses
# téléchargements patientent : sans clé, ou au ralenti, une grosse chaîne
# remplirait le disque et ferait échouer les téléchargements de tout le monde.
MAX_WAITING_AUDIOS = 20

_SELECT_NEXT_SQL = f"""
    WITH held AS MATERIALIZED (
        SELECT r.user_id
        FROM transcription_jobs t
        JOIN source_items i ON i.id = t.source_item_id
        JOIN acquisition_requests r ON r.source_id = i.source_id
        WHERE t.status = 'pending' AND r.user_id IS NOT NULL
        GROUP BY r.user_id
        HAVING count(*) >= $1
    ), paced AS MATERIALIZED (
        -- Chaînes ayant épuisé leur rythme. `claimed_at` survit à la fin du job
        -- et à un redémarrage : aucun des deux n'accélère la chaîne.
        SELECT s.id
        FROM sources s
        JOIN scraping_jobs j ON j.source_id = s.id AND j.command = 'download'
        WHERE j.claimed_at > now() - s.rate_limit_period_s * interval '1 second'
          -- Une vidéo seule n'est pas une chaîne : sa relance n'attend pas.
          AND (SELECT count(*) FROM source_items i WHERE i.source_id = s.id) > 1
        GROUP BY s.id
        HAVING count(*) >= s.rate_limit_jobs
    ), waiting AS MATERIALIZED ({WAITING_CHAINS}
    ), accounts AS MATERIALIZED ({ACCOUNTS}
    ), choice AS MATERIALIZED (
        -- Le compte libre qui a servi il y a le plus longtemps : tous se relaient,
        -- recherches et chaînes confondues. Aucun de libre : la chaîne attend.
        SELECT w.source_id, count(a.id) > 0 AS has_account,
               (array_agg(a.id ORDER BY a.last_call_at NULLS FIRST, a.created_at)
                    FILTER (WHERE a.free_at <= now()))[1] AS account_id
        FROM (SELECT DISTINCT source_id FROM scraping_jobs WHERE status = 'pending') w
        JOIN sources s ON s.id = w.source_id
        LEFT JOIN acquisition_requests r ON r.source_id = s.id
        -- Jamais le compte d'autrui : ses vidéos privées deviendraient lisibles. Un
        -- travail sans propriétaire garde le compte de sa soumission.
        LEFT JOIN accounts a ON CASE WHEN r.user_id IS NULL THEN a.id = s.credentials_id
                                     ELSE a.user_id = r.user_id AND a.platform = s.platform END
        GROUP BY w.source_id
    )
    SELECT j.id, j.source_id, j.source_item_id, j.tenant_id,
           choice.account_id AS credentials_id, j.command, j.priority, j.attempts
    FROM scraping_jobs j
    JOIN choice ON choice.source_id = j.source_id
    LEFT JOIN acquisition_requests q ON q.source_id = j.source_id
    LEFT JOIN source_items i ON i.id = j.source_item_id
    WHERE j.status = 'pending'
      -- Une grosse chaîne met des secondes à entrer dans la file : servie avant la fin,
      -- elle ne donnerait pas sa vidéo la plus récente.
      AND (j.command = 'discover' OR q.status IS DISTINCT FROM 'discovering')
      AND (choice.account_id IS NOT NULL OR NOT choice.has_account)
      AND (j.command <> 'download' OR (
          j.source_id NOT IN (SELECT id FROM paced)
          AND j.source_id NOT IN (SELECT source_id FROM waiting)
          AND j.source_id NOT IN (
              SELECT r.source_id FROM acquisition_requests r JOIN held USING (user_id)
              WHERE r.source_id IS NOT NULL)))
    -- Les recherches d'abord : brèves, elles montrent la liste d'un nouveau travail sans
    -- attendre une grosse chaîne. Une vidéo seule, ou relancée à part (`priority`), passe
    -- aussi devant les chaînes. Puis le travail soumis en premier ; une relance compte
    -- depuis son clic, sinon elle doublerait ce que d'autres ont envoyé avant.
    ORDER BY (j.command = 'discover') DESC,
             j.priority = 0
                 AND EXISTS (SELECT 1 FROM source_items x WHERE x.source_id = j.source_id OFFSET 1),
             CASE WHEN j.priority > 0 THEN j.created_at
                  ELSE COALESCE(q.created_at, j.created_at) END, q.id, {VIDEO_ORDER}, j.id
    FOR UPDATE OF j SKIP LOCKED
    LIMIT 1
"""

# L'arrêt d'un travail ne touche pas un job déjà commencé : remis en attente tel
# quel, il téléchargerait une vidéo dont plus personne ne veut.
_STATUS_AFTER_OUTAGE = """
    CASE WHEN EXISTS (SELECT 1 FROM acquisition_requests r
                       WHERE r.source_id = j.source_id AND r.status = 'cancelled')
         THEN 'cancelled' ELSE 'pending' END
"""

_CLAIM_UPDATE_SQL = """
    UPDATE scraping_jobs
    SET status = 'claimed',
        claimed_by = $1,
        claimed_at = now(),
        credentials_id = $3,
        attempts = attempts + 1,
        updated_at = now()
    WHERE id = $2
"""


async def insert_job(
    *,
    source_id: UUID,
    source_item_id: UUID | None,
    tenant_id: UUID,
    command: str,
    credentials_id: UUID | None = None,
    priority: int = 0,
    pool: asyncpg.Pool | asyncpg.Connection,
) -> UUID:
    """Insert a scraping job. Status defaults to 'pending'."""
    query = """
        INSERT INTO scraping_jobs
            (source_id, source_item_id, tenant_id, credentials_id,
             command, status, priority)
        VALUES ($1, $2, $3, $4, $5, 'pending', $6)
        RETURNING id
    """
    async with db_connection(pool) as conn:
        new_id = await conn.fetchval(
            query, source_id, source_item_id, tenant_id, credentials_id, command, priority
        )
    return new_id  # type: ignore[no-any-return]


async def claim_next_pending_job(worker_id: str, *, pool: asyncpg.Pool) -> dict[str, Any] | None:
    """Atomically claim the next pending job and return its row.

    Returns None when no pending job is available.
    """
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(_SELECT_NEXT_SQL, MAX_WAITING_AUDIOS)
            if row is None:
                return None
            job = dict(row) if not isinstance(row, dict) else row
            account_id = job["credentials_id"]
            await conn.execute(_CLAIM_UPDATE_SQL, worker_id, job["id"], account_id)
            if account_id is not None:
                await db_record_call(job["id"], account_id, conn=conn)
    return job


async def mark_job_processing(job_id: UUID, *, pool: asyncpg.Pool) -> None:
    """Move job to 'processing' status (called when container is about to be launched)."""
    query = """
        UPDATE scraping_jobs
        SET status = 'processing', started_at = now(), updated_at = now()
        WHERE id = $1
    """
    async with pool.acquire() as conn:
        await conn.execute(query, job_id)


async def mark_job_done(job_id: UUID, *, pool: asyncpg.Pool) -> None:
    """Move job to 'done' status with completed_at."""
    query = """
        UPDATE scraping_jobs
        SET status = 'done', completed_at = now(), updated_at = now()
        WHERE id = $1
    """
    async with pool.acquire() as conn:
        await conn.execute(query, job_id)


async def mark_job_failed(job_id: UUID, error: str, *, pool: asyncpg.Pool) -> None:
    """Move job to 'failed' with error message and completed_at."""
    query = """
        UPDATE scraping_jobs
        SET status = 'failed', error = $1, completed_at = now(), updated_at = now()
        WHERE id = $2
    """
    async with pool.acquire() as conn:
        await conn.execute(query, error, job_id)


async def get_last_discover_error(source_id: UUID, *, pool: asyncpg.Pool) -> str | None:
    """Raison du dernier échec d'énumération d'une source ; None s'il n'y en a pas."""
    query = """
        SELECT error FROM scraping_jobs
        WHERE source_id = $1 AND command = 'discover' AND status = 'failed'
        ORDER BY created_at DESC
        LIMIT 1
    """
    async with pool.acquire() as conn:
        return await conn.fetchval(query, source_id)  # type: ignore[no-any-return]


async def get_active_job_for_item(
    source_item_id: UUID, command: str, *, pool: asyncpg.Pool
) -> bool:
    """True si un job pending/claimed/processing existe déjà pour cet item+command.

    Utilisé par roles__select_items pour rester idempotent : une sélection
    répétée ne doit pas ré-enqueuer un download déjà en vol.
    """
    query = """
        SELECT 1 FROM scraping_jobs
        WHERE source_item_id = $1 AND command = $2
          AND status IN ('pending', 'claimed', 'processing')
        LIMIT 1
    """
    async with pool.acquire() as conn:
        row = await conn.fetchval(query, source_item_id, command)
    return row is not None


async def requeue_job(job_id: UUID, *, attempted: bool, pool: asyncpg.Pool) -> None:
    """Remet en attente un job qu'une panne a empêché d'aboutir.

    `attempted` : la tâche avait commencé. Sinon ni l'essai ni les rythmes ne
    comptent : rien n'a été demandé à la plateforme.
    """
    async with pool.acquire() as conn, conn.transaction():
        if not attempted:
            await db_forget_last_call(job_id, conn=conn)
        await conn.execute(
            f"""
            UPDATE scraping_jobs j
            SET status = {_STATUS_AFTER_OUTAGE},
                attempts = CASE WHEN $2 THEN attempts ELSE attempts - 1 END,
                claimed_at = CASE WHEN $2 THEN claimed_at END,
                started_at = NULL, updated_at = now()
            WHERE j.id = $1
            """,
            job_id,
            attempted,
        )


async def cancel_pending_claimed(source_id: UUID, *, pool: asyncpg.Pool) -> int:
    """Annule (status='cancelled') les jobs pending/claimed d'une source.

    Retourne le nombre de lignes modifiées. Les jobs déjà 'processing' ne
    sont pas touchés (cf. roles__cancel_request §2.5 : "jobs pending").
    """
    query = """
        UPDATE scraping_jobs
        SET status = 'cancelled', updated_at = now()
        WHERE source_id = $1 AND status IN ('pending', 'claimed')
    """
    async with pool.acquire() as conn:
        result = await conn.execute(query, source_id)
    return _parse_update_count(result)


def _parse_update_count(execute_result: str) -> int:
    return int(execute_result.split()[-1])


async def requeue_stale_jobs(*, pool: asyncpg.Pool) -> int:
    """Remet les jobs `claimed`/`processing` orphelins en `pending` (reprise crash).

    À appeler au démarrage de la boucle d'orchestration uniquement : suppose un
    seul orchestrator par déploiement.
    Sans ça, un job claimé au moment d'un crash/redéploiement reste bloqué à
    jamais (claim_next_pending_job ne prend que `pending`), et l'item associé
    n'est plus retraitable via select_items (job « en vol »).
    """
    query = f"""
        UPDATE scraping_jobs j
        SET status = {_STATUS_AFTER_OUTAGE}, updated_at = now(),
            -- La prise suivante recomptera l'essai : un redémarrage du backend
            -- n'est pas un échec de la vidéo.
            attempts = GREATEST(attempts - 1, 0)
        WHERE status IN ('claimed', 'processing')
    """
    async with pool.acquire() as conn:
        result = await conn.execute(query)
    return _parse_update_count(result)


async def list_jobs(
    *,
    status: str | None = None,
    tenant_id: UUID | None = None,
    limit: int = 50,
    pool: asyncpg.Pool,
) -> list[dict[str, Any]]:
    """List scraping_jobs newest-first, optionally filtered by status/tenant.

    `tenant_id` scope la liste au tenant de l'appelant : la route REST ne doit
    pas exposer les jobs (ni le tenant_id) d'autrui.
    """
    params: list[Any] = []
    clauses: list[str] = []
    if status is not None:
        params.append(status)
        clauses.append(f"status = ${len(params)}")
    if tenant_id is not None:
        params.append(tenant_id)
        clauses.append(f"tenant_id = ${len(params)}")
    where = ("WHERE " + " AND ".join(clauses) + " ") if clauses else ""
    params.append(limit)
    limit_idx = len(params)
    query = (
        "SELECT id, source_id, source_item_id, tenant_id, command, status, "
        "priority, attempts, error, created_at, started_at, completed_at "
        "FROM scraping_jobs "
        f"{where}"
        f"ORDER BY created_at DESC LIMIT ${limit_idx}"
    )
    async with pool.acquire() as conn:
        rows = await conn.fetch(query, *params)
    return [dict(r) if not isinstance(r, dict) else r for r in rows]
