"""Accès OAuth donnés par les personnes, et leurs codes et jetons, gardés par empreinte."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg


async def db_create_grant(
    *,
    tenant_id: UUID,
    user_id: UUID,
    username: str,
    client_id: str,
    client_name: str,
    resource: str,
    code_hash: str,
    code_expires_at: datetime,
    redirect_uri: str,
    code_challenge: str,
    pool: asyncpg.Pool,
) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await _forget_expired(conn)
        await conn.execute(
            """
            WITH granted AS (
                INSERT INTO oauth_grants
                    (tenant_id, user_id, username, client_id, client_name, resource)
                VALUES ($1, $2, $3, $4, $5, $6) RETURNING id
            )
            INSERT INTO oauth_tokens
                (token_hash, grant_id, kind, expires_at, redirect_uri, code_challenge)
            SELECT $7, id, 'code', $8, $9, $10 FROM granted
            """,
            tenant_id,
            user_id,
            username,
            client_id,
            client_name,
            resource,
            code_hash,
            code_expires_at,
            redirect_uri,
            code_challenge,
        )


async def _forget_expired(conn: asyncpg.Connection) -> None:
    await conn.execute("DELETE FROM oauth_tokens WHERE expires_at < now()")
    await conn.execute(
        "DELETE FROM oauth_grants g "
        "WHERE NOT EXISTS (SELECT 1 FROM oauth_tokens t WHERE t.grant_id = g.id)"
    )


async def db_find_token(
    token_hash: str, *, kind: str, pool: asyncpg.Pool
) -> dict[str, Any] | None:
    """Code ou jeton, même déjà utilisé : c'est l'échange qui sanctionne un rejeu."""
    row = await pool.fetchrow(
        "SELECT t.expires_at, t.redirect_uri, t.code_challenge, g.client_id "
        "FROM oauth_tokens t JOIN oauth_grants g ON g.id = t.grant_id "
        "WHERE t.token_hash = $1 AND t.kind = $2",
        token_hash,
        kind,
    )
    return dict(row) if row else None


async def db_trade_token(
    token_hash: str,
    *,
    access_hash: str,
    access_expires_at: datetime,
    refresh_hash: str,
    refresh_expires_at: datetime,
    pool: asyncpg.Pool,
) -> bool:
    """Échange un code ou un jeton de rafraîchissement, une seule fois.

    Présenté une seconde fois, il a été volé, par le premier ou par le second porteur :
    l'accès entier est retiré, et False rendu.
    """
    async with pool.acquire() as conn, conn.transaction():
        grant_id = await conn.fetchval(
            "UPDATE oauth_tokens SET used_at = now() WHERE token_hash = $1 "
            "AND kind IN ('code', 'refresh') AND used_at IS NULL AND expires_at > now() "
            "RETURNING grant_id",
            token_hash,
        )
        if grant_id is None:
            await conn.execute(
                "DELETE FROM oauth_grants WHERE id = "
                "(SELECT grant_id FROM oauth_tokens WHERE token_hash = $1)",
                token_hash,
            )
            return False
        await conn.executemany(
            "INSERT INTO oauth_tokens (token_hash, grant_id, kind, expires_at) "
            "VALUES ($1, $2, $3, $4)",
            [
                (access_hash, grant_id, "access", access_expires_at),
                (refresh_hash, grant_id, "refresh", refresh_expires_at),
            ],
        )
    return True


async def db_get_grant_owner(
    access_hash: str, *, resource: str, pool: asyncpg.Pool
) -> dict[str, Any] | None:
    """Personne au nom de qui agit ce jeton d'accès ; note son utilisation."""
    row = await pool.fetchrow(
        "SELECT g.id, g.tenant_id, g.user_id, g.username "
        "FROM oauth_tokens t JOIN oauth_grants g ON g.id = t.grant_id "
        "WHERE t.token_hash = $1 AND t.kind = 'access' AND t.expires_at > now() "
        "AND g.resource = $2",
        access_hash,
        resource,
    )
    if row is None:
        return None
    # À la minute près, comme pour une clé d'API : pas une écriture par lecture.
    await pool.execute(
        "UPDATE oauth_grants SET last_used_at = now() WHERE id = $1 "
        "AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')",
        row["id"],
    )
    return dict(row)


async def db_list_grants(*, user_id: UUID, pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Accès encore utilisables ; un accord dont le code n'a jamais servi n'en est pas un."""
    rows = await pool.fetch(
        """
        SELECT g.id, g.client_name, g.client_id, g.created_at, g.last_used_at
        FROM oauth_grants g
        WHERE g.user_id = $1 AND EXISTS (
            SELECT 1 FROM oauth_tokens t
            WHERE t.grant_id = g.id AND t.kind = 'refresh'
              AND t.used_at IS NULL AND t.expires_at > now())
        ORDER BY g.created_at DESC
        """,
        user_id,
    )
    return [dict(row) for row in rows]


async def db_delete_grant(grant_id: UUID, *, user_id: UUID, pool: asyncpg.Pool) -> bool:
    """False si l'accès n'existe pas ou appartient à quelqu'un d'autre."""
    deleted = await pool.fetchval(
        "DELETE FROM oauth_grants WHERE id = $1 AND user_id = $2 RETURNING id", grant_id, user_id
    )
    return deleted is not None
