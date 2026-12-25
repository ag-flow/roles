"""Lecture et marquage des doublons entre réseaux (`source_items.duplicate_of`)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

# Producteurs suivis sur plusieurs réseaux et dont une vidéo attend, a échoué ou
# est un doublon : les autres n'ont rien à régler.
_TO_SETTLE = """
    SELECT r.user_id, COALESCE(i.creator, s.creator) AS creator
    FROM acquisition_requests r
    JOIN sources s ON s.id = r.source_id
    JOIN source_items i ON i.source_id = s.id
    WHERE r.user_id IS NOT NULL AND r.status IN ('acquiring', 'cancelled')
      AND COALESCE(i.creator, s.creator) IS NOT NULL
    GROUP BY 1, 2
    HAVING count(DISTINCT s.platform) > 1
       AND bool_or(i.status IN ('pending_download', 'failed', 'duplicate'))
"""

# $1 : date avant laquelle un texte n'est plus servi.
_VIDEOS = f"""
    SELECT r.user_id, c.creator, r.status = 'cancelled' AS paused,
           i.id, i.status, i.error, i.duplicate_of, s.platform, i.title, i.duration_s,
           -- Avant le téléchargement, YouTube n'annonce que « il y a 3 jours ».
           COALESCE(i.exact_published_at,
                    CASE WHEN s.platform <> 'youtube' THEN i.published_at END) AS published_at,
           EXISTS (
               SELECT 1 FROM scraping_jobs j
               WHERE j.source_item_id = i.id AND j.command = 'download'
                 AND j.status IN ('claimed', 'processing')) AS in_flight,
           i.status = 'transcribed' AND EXISTS (
               SELECT 1 FROM transcription_results t
               WHERE t.source_item_id = i.id AND t.created_at >= $1) AS has_text
    FROM ({_TO_SETTLE}) c
    JOIN acquisition_requests r ON r.user_id = c.user_id
         AND r.status IN ('acquiring', 'cancelled')
    JOIN sources s ON s.id = r.source_id
    JOIN source_items i ON i.source_id = s.id AND COALESCE(i.creator, s.creator) = c.creator
    WHERE NOT i.not_duplicate
    ORDER BY i.id
"""


async def db_list_twin_candidates(
    *, not_before: datetime, conn: asyncpg.Connection | asyncpg.Pool
) -> list[dict[str, Any]]:
    return [dict(row) for row in await conn.fetch(_VIDEOS, not_before)]


async def db_lock_requests(user_ids: list[UUID], *, conn: asyncpg.Connection) -> None:
    """Fait attendre pause, reprise, relance et purge de ces personnes.

    Toujours dans le même ordre, et avant toute écriture : sinon deux transactions
    pourraient s'attendre l'une l'autre.
    """
    await conn.execute(
        "SELECT 1 FROM acquisition_requests WHERE user_id = ANY($1::uuid[]) "
        "ORDER BY id FOR NO KEY UPDATE",
        user_ids,
    )


async def db_mark_duplicates(pairs: dict[UUID, UUID], *, conn: asyncpg.Connection) -> None:
    """`pairs` : chaque doublon et la vidéo gardée à sa place.

    `error` est gardée : elle dit qu'un essai a déjà échoué, et évite de le refaire.
    """
    await conn.execute(
        """
        WITH marked AS (
            UPDATE source_items i
            SET status = 'duplicate', duplicate_of = p.original, updated_at = now()
            FROM unnest($1::uuid[], $2::uuid[]) AS p(id, original)
            WHERE i.id = p.id AND i.status IN ('pending_download', 'failed', 'duplicate')
            RETURNING i.id
        )
        UPDATE scraping_jobs SET status = 'cancelled', updated_at = now()
        WHERE source_item_id IN (SELECT id FROM marked)
          AND command = 'download' AND status = 'pending'
        """,
        list(pairs),
        list(pairs.values()),
    )


async def db_give_up(ids: list[UUID], *, conn: asyncpg.Connection) -> None:
    """Rend leur échec à des doublons dont l'original a échoué aussi, sinon il serait caché."""
    await conn.execute(
        "UPDATE source_items SET status = 'failed', duplicate_of = NULL, updated_at = now() "
        "WHERE id = ANY($1::uuid[]) AND status = 'duplicate'",
        ids,
    )


async def db_reopen_duplicates(ids: list[UUID], *, conn: asyncpg.Connection) -> None:
    """Remet des doublons en téléchargement ; ceux d'un travail en pause attendent sa reprise."""
    await conn.execute(
        """
        WITH reopened AS (
            UPDATE source_items
            SET status = 'pending_download', duplicate_of = NULL, error = NULL, updated_at = now()
            WHERE id = ANY($1::uuid[]) AND status = 'duplicate'
            RETURNING id, source_id, tenant_id
        )
        INSERT INTO scraping_jobs
            (source_id, source_item_id, tenant_id, credentials_id, command, status)
        SELECT o.source_id, o.id, o.tenant_id, s.credentials_id, 'download', 'pending'
        FROM reopened o
        JOIN sources s ON s.id = o.source_id
        JOIN acquisition_requests r ON r.source_id = s.id AND r.status = 'acquiring'
        """,
        ids,
    )


async def db_reopen_orphans(source_id: UUID, *, conn: asyncpg.Connection) -> None:
    """Avant la suppression d'une source : rend à leur réseau les vidéos qu'elle devait remplacer.

    Celles dont le texte a été obtenu restent des doublons : purger ne doit pas les faire
    repayer.
    """
    rows = await conn.fetch(
        """
        SELECT d.id FROM source_items d JOIN source_items o ON o.id = d.duplicate_of
        WHERE o.source_id = $1 AND d.source_id <> $1 AND o.status <> 'transcribed'
        """,
        source_id,
    )
    if rows:
        await db_reopen_duplicates([row["id"] for row in rows], conn=conn)
