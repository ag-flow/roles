"""Helpers DB des clés d'API personnelles (table ``api_keys``)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg

_PUBLIC_COLUMNS = "id, name, prefix, created_at, last_used_at"


async def db_insert_key(
    *,
    tenant_id: UUID,
    user_id: UUID,
    username: str,
    name: str,
    prefix: str,
    key_hash: str,
    pool: asyncpg.Pool,
) -> dict[str, Any]:
    query = (
        "INSERT INTO api_keys (tenant_id, user_id, username, name, prefix, key_hash) "
        f"VALUES ($1, $2, $3, $4, $5, $6) RETURNING {_PUBLIC_COLUMNS}"  # noqa: S608 — constantes
    )
    row = await pool.fetchrow(query, tenant_id, user_id, username, name, prefix, key_hash)
    return dict(row)


async def db_list_keys(*, user_id: UUID, pool: asyncpg.Pool) -> list[dict[str, Any]]:
    query = (
        f"SELECT {_PUBLIC_COLUMNS} FROM api_keys "  # noqa: S608 — constantes
        "WHERE user_id = $1 ORDER BY created_at DESC"
    )
    return [dict(row) for row in await pool.fetch(query, user_id)]


async def db_delete_key(key_id: UUID, *, user_id: UUID, pool: asyncpg.Pool) -> bool:
    """False si la clé n'existe pas ou appartient à quelqu'un d'autre."""
    deleted = await pool.fetchval(
        "DELETE FROM api_keys WHERE id = $1 AND user_id = $2 RETURNING id", key_id, user_id
    )
    return deleted is not None


async def db_get_owner(key_hash: str, *, pool: asyncpg.Pool) -> dict[str, Any] | None:
    """Propriétaire de la clé portant cette empreinte ; note son utilisation."""
    row = await pool.fetchrow(
        "SELECT id, tenant_id, user_id, username FROM api_keys WHERE key_hash = $1", key_hash
    )
    if row is None:
        return None
    # À la minute près : un programme qui interroge en boucle écrirait sinon en
    # base à chaque lecture.
    await pool.execute(
        "UPDATE api_keys SET last_used_at = now() WHERE id = $1 "
        "AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')",
        row["id"],
    )
    return dict(row)
