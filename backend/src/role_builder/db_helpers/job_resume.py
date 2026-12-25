"""Reprise d'un travail en pause (`acquisition_requests.status = 'cancelled'`)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg

from role_builder.db_helpers.account_calls import db_lift_pauses

# Vidéos laissées en plan par la pause. `CANCELLED` : versions précédentes, qui
# marquaient en échec celles dont l'audio attendait sa transcription.
_UNFINISHED = """
    (i.status NOT IN ('transcribed', 'failed', 'duplicate')
     OR (i.status = 'failed' AND i.error = 'CANCELLED'))
"""


# Un doublon n'est réglé qu'une fois le texte de l'original obtenu ; purgé, il l'avait été.
UNSETTLED_DUPLICATE = """
    (i.status = 'duplicate' AND EXISTS (
        SELECT 1 FROM source_items o WHERE o.id = i.duplicate_of AND o.status <> 'transcribed'))
"""


async def db_list_paused_audios(job_id: UUID, *, pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Dernière transcription interrompue de chaque vidéo laissée en plan."""
    rows = await pool.fetch(
        f"""
        SELECT DISTINCT ON (t.source_item_id) t.id, t.audio_path,
               t.provider_job_id IS NOT NULL AND k.id IS NOT NULL AS readable
        FROM acquisition_requests r
        JOIN source_items i ON i.source_id = r.source_id
        JOIN transcription_jobs t ON t.source_item_id = i.id AND t.status = 'cancelled'
        LEFT JOIN user_transcription_keys k ON k.id = t.transcription_key_id
             AND k.status = 'active' AND k.secret_id IS NOT NULL
        WHERE r.id = $1 AND r.status = 'cancelled' AND {_UNFINISHED}
        ORDER BY t.source_item_id, t.created_at DESC
        """,
        job_id,
    )
    return [dict(row) for row in rows]


async def db_resume_job(job_id: UUID, *, transcriptions: list[UUID], pool: asyncpg.Pool) -> bool:
    """Reprend un travail là où sa pause l'a laissé ; faux s'il n'est pas en pause.

    `transcriptions` : celles dont l'audio est encore là. Les autres vidéos sont
    téléchargées de nouveau. C'est le changement d'état qui décide : deux appels
    simultanés ne reprennent pas deux fois.
    """
    async with pool.acquire() as conn, conn.transaction():
        job = await conn.fetchrow(
            """
            UPDATE acquisition_requests r
            SET status = CASE s.status WHEN 'discovered' THEN 'acquiring' ELSE 'discovering' END,
                updated_at = now()
            FROM sources s
            WHERE r.id = $1 AND r.status = 'cancelled' AND s.id = r.source_id
            RETURNING r.source_id, r.status
            """,
            job_id,
        )
        if job is None:
            return False
        await db_lift_pauses(job_id, conn=conn)
        if job["status"] == "discovering":
            await _search_again(conn, job["source_id"])
        else:
            await _transcribe_again(conn, transcriptions)
            await _download_again(conn, job["source_id"])
    return True


async def db_lock_request(transcription_job_id: UUID, *, conn: asyncpg.Connection) -> None:
    """Réserve le travail d'une transcription jusqu'à la fin de la transaction.

    Deux dernières vidéos closes ensemble se verraient sinon chacune inachevée, et
    aucune ne lèverait la pause. Avant toute autre écriture, comme `db_resume_job` :
    dans un autre ordre, les deux s'attendraient l'une l'autre.
    """
    await conn.execute(
        """
        SELECT 1 FROM acquisition_requests r
        JOIN source_items i ON i.source_id = r.source_id
        JOIN transcription_jobs t ON t.source_item_id = i.id
        WHERE t.id = $1 FOR NO KEY UPDATE OF r
        """,
        transcription_job_id,
    )


async def db_lift_finished_pause(item_id: UUID, *, pool: asyncpg.Pool) -> None:
    """Comme `db_close_finished_pause`, après un téléchargement qui a échoué."""
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "SELECT 1 FROM acquisition_requests "
            "WHERE source_id = (SELECT source_id FROM source_items WHERE id = $1) "
            "FOR NO KEY UPDATE",
            item_id,
        )
        await db_close_finished_pause(item_id, conn=conn)


async def db_close_finished_pause(item_id: UUID, *, conn: asyncpg.Connection) -> None:
    """Lève la pause d'un travail dont la dernière vidéo vient de finir.

    Sinon il resterait annoncé en pause alors qu'il n'a plus rien à reprendre.
    """
    await conn.execute(
        f"""
        UPDATE acquisition_requests r SET status = 'acquiring', updated_at = now()
        FROM sources s
        WHERE s.id = (SELECT source_id FROM source_items WHERE id = $1)
          AND r.source_id = s.id AND r.status = 'cancelled' AND s.status = 'discovered'
          AND NOT EXISTS (SELECT 1 FROM source_items i 
                           WHERE i.source_id = s.id
                             AND ({_UNFINISHED} OR {UNSETTLED_DUPLICATE}))
        """,
        item_id,
    )


async def _search_again(conn: asyncpg.Connection, source_id: UUID) -> None:
    # Une recherche que la pause n'a pas encore arrêtée continue simplement.
    await conn.execute(
        """
        INSERT INTO scraping_jobs (source_id, tenant_id, credentials_id, command, status)
        SELECT id, tenant_id, credentials_id, 'discover', 'pending' FROM sources
        WHERE id = $1 AND NOT EXISTS (
            SELECT 1 FROM scraping_jobs
            WHERE source_id = $1 AND command = 'discover'
              AND status IN ('pending', 'claimed', 'processing'))
        """,
        source_id,
    )


async def _transcribe_again(conn: asyncpg.Connection, transcriptions: list[UUID]) -> None:
    # `claimed` et non `pending` : une transcription que la pause n'a pas arrêtée
    # serait sinon demandée, et payée, une seconde fois. Celles dont personne ne
    # s'occupe sont remises en attente par `db_requeue_orphans`. `created_at` : une
    # longue pause ne compte pas dans l'attente que `db_close_hopeless` juge trop longue.
    await conn.execute(
        """
        WITH resumed AS (
            UPDATE transcription_jobs
            SET status = 'claimed', error = NULL, completed_at = NULL,
                created_at = now(), updated_at = now()
            WHERE id = ANY($1::uuid[]) AND status = 'cancelled'
            RETURNING source_item_id
        )
        UPDATE source_items SET status = 'transcribing', error = NULL, updated_at = now()
        WHERE id IN (SELECT source_item_id FROM resumed)
        """,
        transcriptions,
    )


async def _download_again(conn: asyncpg.Connection, source_id: UUID) -> None:
    # `selected` : la pause a pu tomber pendant la mise en file de la chaîne.
    await conn.execute(
        f"""
        WITH reset AS (
            UPDATE source_items i
            SET status = 'pending_download', selected = true, error = NULL, updated_at = now()
            WHERE i.source_id = $1 AND {_UNFINISHED}
              AND NOT EXISTS (
                  SELECT 1 FROM transcription_jobs t
                  WHERE t.source_item_id = i.id AND t.status IN ('pending', 'claimed', 'done'))
            RETURNING i.id, i.source_id, i.tenant_id
        )
        INSERT INTO scraping_jobs
            (source_id, source_item_id, tenant_id, credentials_id, command, status)
        SELECT reset.source_id, reset.id, reset.tenant_id, s.credentials_id, 'download', 'pending'
        FROM reset JOIN sources s ON s.id = reset.source_id
        WHERE NOT EXISTS (
            SELECT 1 FROM scraping_jobs j
            WHERE j.source_item_id = reset.id AND j.command = 'download'
              AND j.status IN ('pending', 'claimed', 'processing'))
        """,
        source_id,
    )
