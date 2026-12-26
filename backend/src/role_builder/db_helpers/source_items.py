"""CRUD asyncpg pour la table `source_items` (cf. migration 0003).

`insert_source_items_bulk` utilise `executemany` avec `ON CONFLICT`
sur la contrainte UNIQUE `(source_id, platform_item_id)` pour idempotence.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from role_builder.creators import normalize_creator
from role_builder.db_helpers.transcription_results import storable

# De la plus récente à la plus ancienne, pour une table nommée `i`. Sans date, l'ordre
# de la plateforme, qui est celui-là. Sert à l'affichage comme à la file.
VIDEO_ORDER = "i.published_at DESC NULLS LAST, i.list_rank NULLS LAST, i.id"

# Une vidéo déjà connue garde son état : la liste complète, reçue en dernier, ne corrige
# que ce qui a été montré pendant la recherche.
_INSERT_SQL = """
    INSERT INTO source_items
        (source_id, tenant_id, platform_item_id, title, duration_s,
         published_at, thumbnail_url, status, caption, tags, url, list_rank, creator)
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
    ON CONFLICT (source_id, platform_item_id) DO UPDATE SET
        list_rank = EXCLUDED.list_rank,
        creator = COALESCE(EXCLUDED.creator, source_items.creator),
        caption = COALESCE(EXCLUDED.caption, source_items.caption)
"""


async def insert_source_items_bulk(
    items: list[dict[str, Any]],
    *,
    source_id: UUID,
    tenant_id: UUID,
    pool: asyncpg.Pool,
) -> int:
    """Bulk-insert items. Returns the count we attempted to insert.

    Items keys: id (=> platform_item_id), url, title, duration_s,
    published_at, thumbnail_url, caption (optionnel),
    tags (optionnel, list[str]), creator (optionnel). Status forced to 'pending_download'.
    Idempotent. L'ordre de `items` est gardé (`list_rank`).
    """
    if not items:
        return 0

    rows = [
        (
            source_id,
            tenant_id,
            item["id"],
            storable(item.get("title")),
            item.get("duration_s"),
            item.get("published_at"),
            item.get("thumbnail_url"),
            "pending_download",
            storable(item.get("caption")),
            item.get("tags"),
            item.get("url"),
            rank,
            normalize_creator(item.get("creator")),
        )
        for rank, item in enumerate(items)
    ]
    async with pool.acquire() as conn:
        await conn.executemany(_INSERT_SQL, rows)
    return len(rows)


async def get_by_platform_id(
    source_id: UUID,
    platform_item_id: str,
    *,
    pool: asyncpg.Pool,
) -> dict[str, Any] | None:
    """Lookup un source_item par sa clé naturelle (source_id, platform_item_id)."""
    query = "SELECT * FROM source_items WHERE source_id = $1 AND platform_item_id = $2"
    async with pool.acquire() as conn:
        row = await conn.fetchrow(query, source_id, platform_item_id)
    if row is None:
        return None
    return dict(row) if not isinstance(row, dict) else row


async def get_by_id(item_id: UUID, *, pool: asyncpg.Pool) -> dict[str, Any] | None:
    """Fetch un source_item par son id ; renvoie ``None`` si absent."""
    query = "SELECT * FROM source_items WHERE id = $1"
    async with pool.acquire() as conn:
        row = await conn.fetchrow(query, item_id)
    if row is None:
        return None
    return dict(row) if not isinstance(row, dict) else row


async def update_source_item_status(
    source_id: UUID,
    platform_item_id: str,
    status: str,
    *,
    audio_path: str | None = None,
    error: str | None = None,
    pool: asyncpg.Pool,
) -> None:
    """Update status (+ optional audio path / error) for a (source_id, platform_item_id)."""
    query = """
        UPDATE source_items
        SET status = $1,
            audio_path = COALESCE($2, audio_path),
            error = COALESCE($3, error),
            updated_at = now()
        WHERE source_id = $4 AND platform_item_id = $5
    """
    async with pool.acquire() as conn:
        await conn.execute(query, status, audio_path, error, source_id, platform_item_id)


async def db_set_details(
    source_id: UUID,
    platform_item_id: str,
    *,
    caption: str | None,
    published_at: datetime | None,
    creator: str | None,
    title: str | None = None,
    duration_s: int | None = None,
    pool: asyncpg.Pool,
) -> None:
    """Précise une vidéo d'après sa propre page, sans la déplacer dans les listes.

    Ce qui manque à la page garde sa valeur.
    """
    await pool.execute(
        """
        UPDATE source_items
        SET caption = COALESCE($3, caption),
            exact_published_at = COALESCE($4, exact_published_at),
            -- Un producteur déjà connu reste : la vidéo quitterait sinon son groupe.
            creator = COALESCE(
                creator, (SELECT s.creator FROM sources s WHERE s.id = source_id), $5),
            -- Donnés pour un fichier web seulement : sa recherche n'ouvre pas le fichier.
            title = COALESCE($6, title),
            duration_s = COALESCE($7, duration_s),
            updated_at = now()
        WHERE source_id = $1 AND platform_item_id = $2
        """,
        source_id,
        platform_item_id,
        storable(caption),
        published_at,
        normalize_creator(creator),
        storable(title),
        duration_s,
    )


async def list_items_by_source(
    source_id: UUID,
    *,
    min_duration_s: int | None = None,
    max_duration_s: int | None = None,
    since_date: datetime | None = None,
    until_date: datetime | None = None,
    title_contains: str | None = None,
    status: str | None = None,
    selected: bool | None = None,
    limit: int | None = 50,
    offset: int = 0,
    pool: asyncpg.Pool,
) -> list[dict[str, Any]]:
    """List items of a source with optional filters; ordered by published_at desc.

    `limit=None` les rend tous.
    """
    clauses = ["source_id = $1"]
    params: list[Any] = [source_id]

    if min_duration_s is not None:
        params.append(min_duration_s)
        clauses.append(f"duration_s >= ${len(params)}")
    if max_duration_s is not None:
        params.append(max_duration_s)
        clauses.append(f"duration_s <= ${len(params)}")
    if since_date is not None:
        params.append(since_date)
        clauses.append(f"published_at >= ${len(params)}")
    if until_date is not None:
        params.append(until_date)
        clauses.append(f"published_at <= ${len(params)}")
    if title_contains is not None:
        params.append(f"%{title_contains}%")
        clauses.append(f"title ILIKE ${len(params)}")
    if status is not None:
        params.append(status)
        clauses.append(f"status = ${len(params)}")
    if selected is not None:
        params.append(selected)
        clauses.append(f"selected = ${len(params)}")

    params.append(limit)
    limit_idx = len(params)
    params.append(offset)
    offset_idx = len(params)

    where = " AND ".join(clauses)
    # Tie-breaker `id` : sans lui, l'ordre entre ex æquo (dates à précision
    # jour, uploads published_at NULL) n'est pas garanti par Postgres → un item
    # apparaîtrait sur deux pages et un autre jamais entre deux appels (BUG-15).
    query = (
        "SELECT * FROM source_items "
        f"WHERE {where} "
        "ORDER BY published_at DESC NULLS LAST, id ASC "
        f"LIMIT ${limit_idx} OFFSET ${offset_idx}"
    )
    async with pool.acquire() as conn:
        rows = await conn.fetch(query, *params)
    return [dict(r) if not isinstance(r, dict) else r for r in rows]


async def count_by_status(source_id: UUID, *, pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Compte les items d'une source groupés par (status, selected).

    Base des `counts` de roles__request_status (§2.3) — repliés côté
    service (pas de mapping vers le vocabulaire de statuts exposé ici).
    """
    query = """
        SELECT status, selected, count(*) AS n
        FROM source_items
        WHERE source_id = $1
        GROUP BY status, selected
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(query, source_id)
    return [dict(r) if not isinstance(r, dict) else r for r in rows]


async def reset_for_retry(
    source_id: UUID, platform_item_id: str, *, pool: asyncpg.Pool
) -> None:
    """Remet un item `failed` à `pending_download`, efface l'erreur (roles__retry_failed)."""
    query = """
        UPDATE source_items
        SET status = 'pending_download', error = NULL, updated_at = now()
        WHERE source_id = $1 AND platform_item_id = $2
    """
    async with pool.acquire() as conn:
        await conn.execute(query, source_id, platform_item_id)


async def select_items(
    source_id: UUID,
    item_ids: list[UUID],
    *,
    deselect_others: bool = False,
    pool: asyncpg.Pool,
) -> int:
    """Mark item_ids as selected. If deselect_others, sets others to false first."""
    async with pool.acquire() as conn:
        if deselect_others:
            await conn.execute(
                "UPDATE source_items "
                "SET selected = false, updated_at = now() "
                "WHERE source_id = $1 AND NOT (id = ANY($2::uuid[]))",
                source_id,
                item_ids,
            )
        result = await conn.execute(
            "UPDATE source_items "
            "SET selected = true, updated_at = now() "
            "WHERE source_id = $1 AND id = ANY($2::uuid[])",
            source_id,
            item_ids,
        )
    # Nombre réel de lignes sélectionnées (pas len(item_ids)) : des ids inconnus,
    # d'une autre source ou en double ne gonflent pas le compteur (BUG-13).
    parts = result.split()
    if len(parts) >= 2 and parts[0].upper() == "UPDATE":
        try:
            return int(parts[1])
        except ValueError:
            return 0
    return 0
