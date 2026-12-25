"""Helpers DB pour user_credentials (insert, list, get, update_status, revoke, delete)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from role_builder.config import settings
from role_builder.db_helpers.account_calls import ACCOUNTS


def get_cookies_b64(platform: str) -> str:
    """Return the platform-specific cookies B64 from Settings.

    Empty string for unknown platform or unset cookie. Lookup is
    case-insensitive on the platform name.
    """
    key = platform.lower()
    if key == "youtube":
        return settings.youtube_cookies_b64
    if key == "instagram":
        return settings.instagram_cookies_b64
    if key == "tiktok":
        return settings.tiktok_cookies_b64
    return ""


async def insert_user_credential(
    *,
    tenant_id: UUID,
    user_id: UUID,
    platform: str,
    label: str | None,
    secret_id: UUID,
    status: str = "active",
    last_validated_at: datetime | None = None,
    expires_at: datetime | None = None,
    pool: asyncpg.Pool,
) -> UUID:
    """INSERT INTO user_credentials RETURNING id.

    Le credential référence un user_secrets (secret_id, type *-cookies) —
    il ne porte plus la référence vault lui-même.
    """
    query = (
        "INSERT INTO user_credentials "
        "(tenant_id, user_id, platform, label, secret_id, status, "
        "last_validated_at, expires_at, number) "
        "SELECT $1, $2, $3, $4, $5, $6, $7, $8, COALESCE(max(number), 0) + 1 "
        "FROM user_credentials WHERE user_id = $2 AND platform = $3 "
        "RETURNING id"
    )
    values = (
        tenant_id, user_id, platform, label, secret_id, status, last_validated_at, expires_at
    )  # fmt: skip
    async with pool.acquire() as conn:
        while True:
            try:
                return await conn.fetchval(query, *values)  # type: ignore[return-value]
            except asyncpg.UniqueViolationError as exc:
                # Un autre ajout, au même instant, a pris ce numéro : au suivant.
                if exc.constraint_name != "user_credentials_number_key":
                    raise


async def list_credentials(
    *,
    user_id: UUID,
    platform: str | None = None,
    pool: asyncpg.Pool,
) -> list[dict[str, Any]]:
    """Comptes d'une personne, le dernier ajouté d'abord.

    `paused_until` : fin de la mise de côté après des échecs de suite, sinon None.
    `failed_count` : appels ratés par la faute du compte, sur les `calls_count` faits.
    """
    rows = await pool.fetch(
        f"""
        WITH accounts AS ({ACCOUNTS})
        SELECT c.*, CASE WHEN a.paused_until > now() THEN a.paused_until END AS paused_until,
               calls.calls_count, calls.failed_count
        FROM user_credentials c LEFT JOIN accounts a ON a.id = c.id
        CROSS JOIN LATERAL (
            SELECT count(*) AS calls_count, count(*) FILTER (WHERE failed) AS failed_count
            FROM account_calls WHERE credentials_id = c.id
        ) calls
        WHERE c.user_id = $1 AND ($2::text IS NULL OR c.platform = $2)
        ORDER BY c.created_at DESC
        """,
        user_id,
        platform,
    )
    return [dict(row) for row in rows]


async def get_credential(
    cred_id: UUID,
    *,
    user_id: UUID,
    pool: asyncpg.Pool,
) -> dict[str, Any] | None:
    """SELECT WHERE id=$1 AND user_id=$2 (sécurité multi-user)."""
    query = "SELECT * FROM user_credentials WHERE id = $1 AND user_id = $2"
    async with pool.acquire() as conn:
        row = await conn.fetchrow(query, cred_id, user_id)
    if row is None:
        return None
    return dict(row) if not isinstance(row, dict) else row


async def get_credential_by_id(
    cred_id: UUID,
    *,
    pool: asyncpg.Pool,
) -> dict[str, Any] | None:
    """SELECT WHERE id=$1 sans scoping user — usage interne (orchestrateur).

    La ligne porte user_id + secret_id : le lecteur résout ensuite le secret
    au nom de son propriétaire.
    """
    query = "SELECT * FROM user_credentials WHERE id = $1"
    async with pool.acquire() as conn:
        row = await conn.fetchrow(query, cred_id)
    if row is None:
        return None
    return dict(row) if not isinstance(row, dict) else row


async def update_credential_status(
    cred_id: UUID,
    *,
    status: str,
    last_validated_at: datetime | None = None,
    pool: asyncpg.Pool,
) -> None:
    """UPDATE status (et last_validated_at si fourni), updated_at=now() WHERE id=$1."""
    if last_validated_at is not None:
        query = (
            "UPDATE user_credentials "
            "SET status = $2, last_validated_at = $3, updated_at = now() "
            "WHERE id = $1"
        )
        async with pool.acquire() as conn:
            await conn.execute(query, cred_id, status, last_validated_at)
    else:
        query = "UPDATE user_credentials SET status = $2, updated_at = now() WHERE id = $1"
        async with pool.acquire() as conn:
            await conn.execute(query, cred_id, status)


async def db_set_rate_limit(
    cred_id: UUID, *, user_id: UUID, jobs: int | None, period_s: int | None, pool: asyncpg.Pool
) -> bool:
    """Règle le rythme d'un compte ; False s'il n'est pas à cette personne."""
    result = await pool.execute(
        "UPDATE user_credentials SET rate_limit_jobs = $3, rate_limit_period_s = $4, "
        "updated_at = now() WHERE id = $1 AND user_id = $2",
        cred_id,
        user_id,
        jobs,
        period_s,
    )
    return result == "UPDATE 1"


async def revoke_credential(cred_id: UUID, *, pool: asyncpg.Pool) -> None:
    """UPDATE status='revoked', updated_at=now() WHERE id=$1."""
    query = "UPDATE user_credentials SET status = 'revoked', updated_at = now() WHERE id = $1"
    async with pool.acquire() as conn:
        await conn.execute(query, cred_id)


async def delete_credential(cred_id: UUID, *, pool: asyncpg.Pool) -> None:
    """DELETE FROM user_credentials WHERE id=$1."""
    query = "DELETE FROM user_credentials WHERE id = $1"
    async with pool.acquire() as conn:
        await conn.execute(query, cred_id)


async def get_active_credential_for_platform(
    platform: str, *, user_id: UUID | None = None, pool: asyncpg.Pool
) -> dict[str, Any] | None:
    """Dernière credential active de cette personne pour une plateforme.

    Sans `user_id` (façade MCP, qui n'identifie personne) : tous comptes confondus.
    Avec, jamais celle d'autrui : ses vidéos privées deviendraient lisibles.
    """
    query = (
        "SELECT * FROM user_credentials "
        "WHERE platform = $1 AND status = 'active' "
        "AND ($2::uuid IS NULL OR user_id = $2) "
        "ORDER BY created_at DESC LIMIT 1"
    )
    async with pool.acquire() as conn:
        row = await conn.fetchrow(query, platform, user_id)
    if row is None:
        return None
    return dict(row) if not isinstance(row, dict) else row
