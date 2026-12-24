"""Lecture des travaux d'une personne (`acquisition_requests` et ses vidéos)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg

_SELECT_JOBS = """
    SELECT r.id, r.status, r.created_at, r.source_id, s.url, s.platform,
           v.total, v.selected, v.audio_ready, v.transcribed, v.failed,
           v.only_title, v.only_error,
           (SELECT j.error FROM scraping_jobs j
             WHERE j.source_id = r.source_id AND j.command = 'discover' AND j.status = 'failed'
             ORDER BY j.created_at DESC LIMIT 1) AS discover_error
    FROM acquisition_requests r
    JOIN sources s ON s.id = r.source_id
    CROSS JOIN LATERAL (
        SELECT count(*) AS total,
               count(*) FILTER (WHERE i.selected) AS selected,
               count(*) FILTER (WHERE i.status IN
                   ('audio_ready', 'queued_transcription', 'transcribing')) AS audio_ready,
               count(*) FILTER (WHERE i.status = 'transcribed') AS transcribed,
               count(*) FILTER (WHERE i.status = 'failed') AS failed,
               CASE WHEN count(*) = 1 THEN min(i.title) END AS only_title,
               CASE WHEN count(*) = 1 THEN min(i.error) END AS only_error
        FROM source_items i WHERE i.source_id = r.source_id
    ) v
    WHERE r.user_id = $1
"""


async def db_list_jobs(*, user_id: UUID, limit: int, pool: asyncpg.Pool) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        _SELECT_JOBS + " ORDER BY r.created_at DESC, r.id LIMIT $2", user_id, limit
    )
    return [dict(row) for row in rows]


async def db_get_job(job_id: UUID, *, user_id: UUID, pool: asyncpg.Pool) -> dict[str, Any] | None:
    """None si le travail n'existe pas ou appartient à quelqu'un d'autre."""
    row = await pool.fetchrow(_SELECT_JOBS + " AND r.id = $2", user_id, job_id)
    return dict(row) if row is not None else None


async def db_list_videos(source_id: UUID, *, pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Toutes les vidéos d'un travail, la plus récente d'abord."""
    # L'item reste `pending_download` pendant tout son téléchargement : c'est
    # la file qui sait s'il a commencé.
    rows = await pool.fetch(
        """
        SELECT i.id, i.url, i.title, i.duration_s, i.status, i.error,
               EXISTS (SELECT 1 FROM scraping_jobs j
                        WHERE j.source_item_id = i.id AND j.command = 'download'
                          AND j.status = 'processing') AS downloading
        FROM source_items i
        WHERE i.source_id = $1
        ORDER BY i.published_at DESC NULLS LAST, i.id
        """,
        source_id,
    )
    return [dict(row) for row in rows]
