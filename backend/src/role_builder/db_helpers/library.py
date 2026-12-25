"""Toutes les vidéos d'une personne, avec leur producteur et leur état."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

# Place d'une vidéo dans la liste : producteurs par nom, inconnus à la fin, puis l'ordre de
# VIDEO_ORDER. Sans aucun NULL, elle se compare d'un bloc et sert de repère de page : un
# simple décalage sauterait des vidéos quand un état change entre deux pages.
_PLACE = """i.creator IS NULL, COALESCE(i.creator, ''), i.platform,
    COALESCE(-extract(epoch FROM i.published_at)::float8, 1e18),
    COALESCE(i.list_rank, 2147483647), i.id"""
Place = tuple[bool, str, str, float, int, UUID]

# $1 : la personne. $2 : date avant laquelle un texte n'est plus servi, même si la
# purge ne l'a pas encore supprimé.
_VIDEOS = """
    SELECT i.id AS key, s.platform, COALESCE(i.url, s.url) AS url, i.title, i.caption,
           COALESCE(i.creator, s.creator) AS creator,
           CASE WHEN i.status = 'transcribed' THEN
                    CASE WHEN EXISTS (SELECT 1 FROM transcription_results t
                                       WHERE t.source_item_id = i.id AND t.created_at >= $2)
                         THEN 'succeeded' ELSE 'expired' END
                WHEN i.status = 'duplicate' THEN 'duplicate'
                WHEN i.status = 'failed' OR r.status IN ('cancelled', 'failed') THEN 'failed'
                ELSE 'in_progress' END AS status,
           CASE WHEN i.status IN ('transcribed', 'duplicate') THEN NULL
                WHEN i.status = 'failed' THEN i.error
                WHEN r.status = 'cancelled' THEN 'CANCELLED'
                WHEN r.status = 'failed' THEN 'SEARCH_FAILED' END AS error,
           i.published_at, i.list_rank, i.id,
           COALESCE(i.exact_published_at, i.published_at) AS shown_at,
           i.duplicate_of
    FROM acquisition_requests r
    JOIN sources s ON s.id = r.source_id
    JOIN source_items i ON i.source_id = r.source_id
    WHERE r.user_id = $1
"""

# Sans eux, une recherche en cours ou échouée passerait pour un travail jamais envoyé.
_LINKS_WITHOUT_VIDEO = """
    SELECT NULL::uuid, s.platform, s.url, NULL, NULL, s.creator,
           CASE WHEN r.status = 'discovering' THEN 'in_progress' ELSE 'failed' END,
           CASE WHEN r.status = 'cancelled' THEN 'CANCELLED'
                WHEN r.status = 'failed' THEN
                    (SELECT j.error FROM scraping_jobs j
                      WHERE j.source_id = s.id AND j.command = 'discover' AND j.status = 'failed'
                      ORDER BY j.created_at DESC LIMIT 1) END,
           NULL::timestamptz, NULL::integer, r.id, NULL::timestamptz, NULL::uuid
    FROM acquisition_requests r
    JOIN sources s ON s.id = r.source_id
    WHERE r.user_id = $1
      AND NOT EXISTS (SELECT 1 FROM source_items i WHERE i.source_id = r.source_id)
"""

_FILTERED = f"""
    WITH entries AS ({_VIDEOS} UNION ALL {_LINKS_WITHOUT_VIDEO})
    SELECT %s FROM entries i
    WHERE ($3::text IS NULL OR i.creator = $3)
      AND ($4::text IS NULL OR i.platform = $4)
      AND ($5::text IS NULL OR i.status = $5)
"""


async def db_list_library(
    *,
    user_id: UUID,
    not_before: datetime,
    creator: str | None,
    platform: str | None,
    status: str | None,
    limit: int,
    after: Place | None,
    pool: asyncpg.Pool,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Une page de vidéos, puis leur nombre par état, toutes pages confondues."""
    filters = (user_id, not_before, creator, platform, status)
    rows = await pool.fetch(
        _FILTERED % f"i.*, ROW({_PLACE}) AS place"
        + ("" if after is None else f" AND ({_PLACE}) > ($7, $8, $9, $10, $11, $12)")
        + f" ORDER BY {_PLACE} LIMIT $6",
        *filters,
        limit,
        *(after or ()),
    )
    counts = await pool.fetch(_FILTERED % "i.status, count(*) AS n" + " GROUP BY 1", *filters)
    return [dict(row) for row in rows], {row["status"]: row["n"] for row in counts}


async def db_read_library(
    keys: list[UUID], *, user_id: UUID, not_before: datetime, pool: asyncpg.Pool
) -> dict[UUID, dict[str, Any]]:
    """Vidéos demandées et leur dernier texte ; celles d'autrui sont absentes."""
    rows = await pool.fetch(
        f"""
        SELECT v.*, t.content, t.created_at
        FROM ({_VIDEOS} AND i.id = ANY($3::uuid[])) v
        LEFT JOIN LATERAL (
            SELECT content, created_at FROM transcription_results
            WHERE source_item_id = v.key AND created_at >= $2
            ORDER BY created_at DESC LIMIT 1
        ) t ON v.status = 'succeeded'
        """,
        user_id,
        not_before,
        keys,
    )
    return {
        # asyncpg rend le jsonb en texte.
        row["key"]: {**row, "content": json.loads(row["content"]) if row["content"] else None}
        for row in rows
    }
