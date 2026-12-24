"""Accès asyncpg à `transcription_results` (cf. migration 0014)."""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any
from uuid import UUID

import asyncpg


async def db_ensure_partition(day: date, *, pool: asyncpg.Pool) -> bool:
    """Crée la partition du jour ; False si elle existe ou ne peut pas l'être."""
    async with pool.acquire() as conn:
        return bool(await conn.fetchval("SELECT ensure_transcription_results_partition($1)", day))


async def db_drop_results_before(cutoff: datetime, *, pool: asyncpg.Pool) -> int:
    """Supprime les partitions entièrement antérieures à `cutoff`, rend leur nombre."""
    async with pool.acquire() as conn:
        return int(await conn.fetchval("SELECT drop_transcription_results_before($1)", cutoff))


async def db_get_latest_result(
    source_item_id: UUID, *, tenant_id: UUID, not_before: datetime, pool: asyncpg.Pool
) -> dict[str, Any] | None:
    """Résultat le plus récent d'un item, `content` décodé ; None si aucun."""
    query = """
        SELECT content, created_at
        FROM transcription_results
        WHERE source_item_id = $1 AND tenant_id = $2 AND created_at >= $3
        ORDER BY created_at DESC
        LIMIT 1
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(query, source_item_id, tenant_id, not_before)
    if row is None:
        return None
    # asyncpg rend le jsonb en texte : décodé ici, sinon l'appelant recevrait
    # une chaîne JSON à l'intérieur du JSON.
    return {"content": json.loads(row["content"]), "created_at": row["created_at"]}


def storable(value: Any) -> Any:
    """Retire ce que PostgreSQL refuse dans un `jsonb` : le texte est déjà payé."""
    if isinstance(value, dict):
        return {key: storable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [storable(item) for item in value]
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    return value
