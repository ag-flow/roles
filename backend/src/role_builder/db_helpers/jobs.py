"""Lecture et relance des travaux d'une personne (`acquisition_requests` et ses vidéos)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg

from role_builder.db_helpers.account_calls import ACCOUNTS, db_lift_pauses
from role_builder.db_helpers.job_resume import UNSETTLED_DUPLICATE
from role_builder.db_helpers.scraping_jobs import MAX_WAITING_AUDIOS, WAITING_CHAINS
from role_builder.db_helpers.source_items import VIDEO_ORDER

# Vidéos du travail `r`, comptées par état. Partagé avec les rappels de fin de travail : comptés
# à part, le client serait prévenu quand l'écran dit encore « en cours ».
VIDEO_COUNTS = f"""
        SELECT count(*) AS total,
               count(*) FILTER (WHERE i.selected) AS selected,
               count(*) FILTER (WHERE i.status IN
                   ('audio_ready', 'queued_transcription', 'transcribing')) AS audio_ready,
               count(*) FILTER (WHERE i.status = 'transcribed') AS transcribed,
               count(*) FILTER (WHERE i.status = 'failed') AS failed,
               count(*) FILTER (WHERE i.status = 'duplicate') AS duplicates,
               count(*) FILTER (WHERE {UNSETTLED_DUPLICATE}) AS unsettled,
               CASE WHEN count(*) = 1 THEN min(i.title) END AS only_title,
               CASE WHEN count(*) = 1 THEN min(i.error) END AS only_error
        FROM source_items i WHERE i.source_id = r.source_id
"""

# `next_download_at` reprend les règles de `claim_next_pending_job` : la N-ième prise
# la plus récente libère la suivante une période plus tard.
_SELECT_JOBS = f"""
    WITH accounts AS MATERIALIZED ({ACCOUNTS}
    ), waiting AS MATERIALIZED ({WAITING_CHAINS}
    )
    SELECT r.id, r.tenant_id, r.request_key, r.status, r.created_at, r.source_id, s.url, s.platform,
           s.status = 'discovered' AS search_completed,
           s.rate_limit_jobs, s.rate_limit_period_s,
           v.total, v.selected, v.audio_ready, v.transcribed, v.failed, v.duplicates, v.unsettled,
           v.only_title, v.only_error,
           (SELECT j.error FROM scraping_jobs j
             WHERE j.source_id = r.source_id AND j.command = 'discover' AND j.status = 'failed'
             ORDER BY j.created_at DESC LIMIT 1) AS discover_error,
           r.source_id IN (SELECT source_id FROM waiting) AS waiting_for_previous,
           CASE WHEN r.source_id NOT IN (SELECT source_id FROM waiting)
                 AND EXISTS (SELECT 1 FROM scraping_jobs j
                              WHERE j.source_id = s.id AND j.command = 'download'
                                AND j.status = 'pending')
                 -- Retenus par les transcriptions en retard : aucune heure à annoncer.
                 AND (SELECT count(*) FROM transcription_jobs t
                       JOIN source_items i ON i.id = t.source_item_id
                       JOIN acquisition_requests o ON o.source_id = i.source_id
                       WHERE t.status = 'pending' AND o.user_id = $1) < $2
                THEN GREATEST(
                    now(),
                    CASE WHEN v.total > 1 THEN
                        (SELECT j.claimed_at FROM scraping_jobs j
                          WHERE j.source_id = s.id AND j.command = 'download'
                            AND j.claimed_at IS NOT NULL
                          ORDER BY j.claimed_at DESC OFFSET s.rate_limit_jobs - 1 LIMIT 1)
                        + s.rate_limit_period_s * interval '1 second' END,
                    -- Le premier compte libre prend la vidéo.
                    (SELECT min(a.free_at) FROM accounts a
                      WHERE a.user_id = r.user_id AND a.platform = s.platform))
           END AS next_download_at,
           c.status AS callback_status, c.attempts AS callback_attempts,
           c.next_attempt_at AS callback_next_attempt_at, c.last_error AS callback_last_error
    FROM acquisition_requests r
    JOIN sources s ON s.id = r.source_id
    LEFT JOIN job_callbacks c ON c.job_id = r.id
    CROSS JOIN LATERAL (
        {VIDEO_COUNTS}
    ) v
    WHERE r.user_id = $1
"""


async def db_list_jobs(*, user_id: UUID, limit: int, pool: asyncpg.Pool) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        _SELECT_JOBS + " ORDER BY r.created_at DESC, r.id LIMIT $3", user_id, MAX_WAITING_AUDIOS, limit
    )
    return [dict(row) for row in rows]


async def db_get_job(job_id: UUID, *, user_id: UUID, pool: asyncpg.Pool) -> dict[str, Any] | None:
    """None si le travail n'existe pas ou appartient à quelqu'un d'autre."""
    row = await pool.fetchrow(_SELECT_JOBS + " AND r.id = $3", user_id, MAX_WAITING_AUDIOS, job_id)
    return dict(row) if row is not None else None


async def db_set_pace(
    job_id: UUID,
    *,
    user_id: UUID,
    rate_limit_jobs: int | None,
    rate_limit_period_s: int | None,
    pool: asyncpg.Pool,
) -> None:
    """Règle le rythme de la chaîne ; sans effet sur le travail de quelqu'un d'autre."""
    await pool.execute(
        """
        UPDATE sources s
        SET rate_limit_jobs = $3, rate_limit_period_s = $4, updated_at = now()
        FROM acquisition_requests r
        WHERE r.id = $1 AND r.user_id = $2 AND s.id = r.source_id
        """,
        job_id,
        user_id,
        rate_limit_jobs,
        rate_limit_period_s,
    )


async def db_list_videos(source_id: UUID, *, pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Toutes les vidéos d'un travail, la plus récente d'abord."""
    # L'item reste `pending_download` pendant tout son téléchargement : c'est
    # la file qui sait s'il a commencé.
    rows = await pool.fetch(
        f"""
        WITH next_download AS (
            SELECT j.source_item_id
            FROM scraping_jobs j JOIN source_items i ON i.id = j.source_item_id
            WHERE j.source_id = $1 AND j.command = 'download' AND j.status = 'pending'
            ORDER BY j.priority DESC, {VIDEO_ORDER} LIMIT 1
        ), transcribed AS (
            -- Le job plutôt que le transcript : il reste après l'expiration du texte.
            SELECT DISTINCT ON (t.source_item_id) t.source_item_id, t.provider_used
            FROM transcription_jobs t
            JOIN source_items i ON i.id = t.source_item_id
            WHERE i.source_id = $1 AND t.status = 'done'
            ORDER BY t.source_item_id, t.completed_at DESC
        ), downloaded AS (
            -- Le job plutôt que `account_calls`, dont les lignes partent avec un compte
            -- révoqué : resterait alors le compte d'un essai précédent.
            SELECT DISTINCT ON (j.source_item_id) j.source_item_id, j.credentials_id
            FROM scraping_jobs j
            WHERE j.source_id = $1 AND j.command = 'download' AND j.claimed_at IS NOT NULL
            ORDER BY j.source_item_id, j.claimed_at DESC
        )
        SELECT i.id, i.url, i.title, i.duration_s, i.status, i.error,
               EXISTS (SELECT 1 FROM scraping_jobs j
                        WHERE j.source_item_id = i.id AND j.command = 'download'
                          AND j.status = 'processing') AS downloading,
               EXISTS (SELECT 1 FROM next_download n WHERE n.source_item_id = i.id) AS is_next,
               t.provider_used AS transcribed_by, d.credentials_id AS account_id,
               o.id AS original_id, os.platform AS original_platform,
               COALESCE(o.url, os.url) AS original_url,
               o.status = 'transcribed' AS original_transcribed
        FROM source_items i
        LEFT JOIN transcribed t ON t.source_item_id = i.id
        LEFT JOIN downloaded d ON d.source_item_id = i.id
        LEFT JOIN source_items o ON o.id = i.duplicate_of
        LEFT JOIN sources os ON os.id = o.source_id
        WHERE i.source_id = $1
        ORDER BY {VIDEO_ORDER}
        """,
        source_id,
    )
    return [dict(row) for row in rows]


async def db_retry_job(
    job_id: UUID,
    *,
    credentials_id: UUID | None,
    video_id: UUID | None = None,
    pool: asyncpg.Pool,
) -> int:
    """Remet en file ce qui a échoué : la recherche des vidéos, sinon les vidéos.

    `video_id` : cette vidéo seulement, avant toutes les autres ; sans effet si c'est la
    recherche qui a échoué. Un doublon demandé ainsi ne sera plus écarté.

    Rend le nombre de tâches relancées ; 0 si rien n'a échoué ou si le travail est
    annulé. C'est le changement d'état qui décide : deux appels simultanés ne
    relancent pas deux fois.
    """
    async with pool.acquire() as conn, conn.transaction():
        # Avant toute écriture, comme `db_purge_job` : dans un autre ordre, les deux
        # s'attendraient l'une l'autre.
        await conn.execute(
            "SELECT 1 FROM acquisition_requests WHERE id = $1 FOR NO KEY UPDATE", job_id
        )
        await db_lift_pauses(job_id, conn=conn)
        await conn.execute(
            "UPDATE sources SET credentials_id = $2, updated_at = now() "
            "WHERE id = (SELECT source_id FROM acquisition_requests WHERE id = $1)",
            job_id,
            credentials_id,
        )
        searches = await conn.fetch(
            """
            WITH reopened AS (
                UPDATE acquisition_requests SET status = 'discovering', updated_at = now()
                WHERE id = $1 AND status = 'failed' AND $3::uuid IS NULL
                RETURNING source_id, tenant_id
            ), source AS (
                UPDATE sources SET status = 'pending_discovery', updated_at = now()
                WHERE id IN (SELECT source_id FROM reopened)
            )
            INSERT INTO scraping_jobs (source_id, tenant_id, credentials_id, command, status)
            SELECT source_id, tenant_id, $2, 'discover', 'pending' FROM reopened
            RETURNING id
            """,
            job_id,
            credentials_id,
            video_id,
        )
        if searches:
            return len(searches)
        downloads = await conn.fetch(
            """
            WITH reset AS (
                UPDATE source_items i
                SET status = 'pending_download', error = NULL, duplicate_of = NULL,
                    not_duplicate = i.not_duplicate OR i.status = 'duplicate', updated_at = now()
                FROM acquisition_requests r
                WHERE r.id = $1
                  AND i.source_id = r.source_id
                  AND ((i.status = 'failed' AND $3::uuid IS NULL AND r.status <> 'cancelled')
                       OR (i.status = 'failed' AND i.id = $3
                           AND r.status NOT IN ('cancelled', 'failed'))
                       -- En pause aussi : la vidéo attendra alors la reprise.
                       OR (i.status = 'duplicate' AND i.id = $3 AND r.status <> 'failed'))
                RETURNING i.id, i.source_id, i.tenant_id, r.status = 'cancelled' AS paused
            ), queued AS (
                INSERT INTO scraping_jobs
                    (source_id, source_item_id, tenant_id, credentials_id, command, status, priority)
                SELECT source_id, id, tenant_id, $2, 'download', 'pending',
                       CASE WHEN $3::uuid IS NULL THEN 0 ELSE 1 END FROM reset WHERE NOT paused
            )
            SELECT id FROM reset
            """,
            job_id,
            credentials_id,
            video_id,
        )
    return len(downloads)
