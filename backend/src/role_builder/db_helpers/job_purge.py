"""Suppression définitive d'un travail, de ses vidéos et de leurs textes."""

from __future__ import annotations

from uuid import UUID

import asyncpg

from role_builder.db_helpers.twins import db_lock_requests, db_reopen_orphans


class JobBusyError(Exception):
    """Un téléchargement ou une transcription de ce travail n'est pas fini."""


async def db_purge_job(
    job_id: UUID,
    *,
    user_id: UUID,
    running: list[UUID],
    usd_per_hour: dict[str, float],
    pool: asyncpg.Pool,
) -> UUID | None:
    """Rend l'id de la source supprimée, ou None si le travail n'existe pas ou plus.

    `running` : transcriptions que le backend mène encore, celles d'un travail en pause
    comprises. `usd_per_hour` : tarif de chaque service. Le rythme des clés et celui des
    comptes ne sont pas touchés.
    """
    async with pool.acquire() as conn, conn.transaction():
        # Ses doublons dans d'autres travaux vont peut-être repartir : eux non plus ne doivent
        # pas être mis en pause au même moment.
        await db_lock_requests([user_id], conn=conn)
        source_id = await conn.fetchval(
            # Relance et reprise réservent la même ligne en premier : elles passent avant et
            # se voient ci-dessous, ou après et ne trouvent plus rien.
            "SELECT source_id FROM acquisition_requests WHERE id = $1 AND user_id = $2 FOR UPDATE",
            job_id,
            user_id,
        )
        if source_id is None:
            return None
        busy = await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM scraping_jobs
                WHERE source_id = $1 AND status IN ('pending', 'claimed', 'processing')
            ) OR EXISTS (
                -- Supprimée en route, une transcription serait facturée sans être comptée.
                SELECT 1 FROM transcription_jobs t
                JOIN source_items i ON i.id = t.source_item_id
                WHERE i.source_id = $1
                  AND (t.status IN ('pending', 'claimed') OR t.id = ANY($2::uuid[]))
            )
            """,
            source_id,
            running,
        )
        if busy:
            raise JobBusyError
        await _count_unread_transcriptions(conn, source_id, usd_per_hour)
        await db_reopen_orphans(source_id, conn=conn)
        await conn.execute("DELETE FROM acquisition_requests WHERE id = $1", job_id)
        # Emporte les vidéos, leurs jobs et leurs textes.
        await conn.execute("DELETE FROM sources WHERE id = $1", source_id)
    return source_id


async def _count_unread_transcriptions(
    conn: asyncpg.Connection, source_id: UUID, usd_per_hour: dict[str, float]
) -> None:
    """Ajoute à la dépense les demandes acceptées par un service et jamais relues.

    Une pause les a laissées en plan : elles seront facturées, et le job qui part avec
    ce travail en est la seule trace. Même estimation que pour celles en cours.
    """
    await conn.execute(
        """
        UPDATE user_transcription_keys k
        SET current_month_spend_usd = COALESCE(k.current_month_spend_usd, 0) + unread.usd,
            updated_at = now()
        FROM (
            SELECT t.transcription_key_id AS key_id,
                   sum(COALESCE(i.duration_s, 3600) / 3600.0 * rate.usd) AS usd
            FROM transcription_jobs t
            JOIN source_items i ON i.id = t.source_item_id
            JOIN user_transcription_keys uk ON uk.id = t.transcription_key_id
            JOIN unnest($2::text[], $3::float8[]) AS rate(provider, usd)
              ON rate.provider = uk.provider
            WHERE i.source_id = $1 AND t.status = 'cancelled' AND t.provider_job_id IS NOT NULL
            GROUP BY 1
        ) unread
        WHERE k.id = unread.key_id
        """,
        source_id,
        list(usd_per_hour),
        list(usd_per_hour.values()),
    )
