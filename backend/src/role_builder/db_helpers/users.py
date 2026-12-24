"""Helpers DB des comptes locaux (table ``users``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

import asyncpg

_COLUMNS = "id, tenant_id, username, password_hash, role, session_id"


@dataclass(frozen=True)
class Account:
    """Compte local. L'empreinte du mot de passe est masquée de l'affichage."""

    id: UUID
    tenant_id: UUID
    username: str
    password_hash: str = field(repr=False)
    role: str
    session_id: UUID


def _account(row: asyncpg.Record | None) -> Account | None:
    return Account(**dict(row)) if row is not None else None


async def has_account(*, pool: asyncpg.Pool) -> bool:
    """True dès qu'un compte existe."""
    return await pool.fetchval("SELECT EXISTS (SELECT 1 FROM users)")


async def insert_first_admin(
    *,
    account_id: UUID,
    tenant_id: UUID,
    username: str,
    email_hash: str,
    password_hash: str,
    pool: asyncpg.Pool,
) -> Account | None:
    """Crée l'admin si aucun compte n'existe, sinon rend None.

    `account_id` doit être le même pour tous les appelants : deux inscriptions
    simultanées voient toutes deux la table vide, et c'est la clef primaire qui
    n'en laisse passer qu'une.
    """
    query = (
        "INSERT INTO users (id, tenant_id, username, email_hash, password_hash, role) "
        "SELECT $1, $2, $3, $4, $5, 'admin' "
        "WHERE NOT EXISTS (SELECT 1 FROM users) "
        "ON CONFLICT DO NOTHING "
        f"RETURNING {_COLUMNS}"  # noqa: S608 — colonnes constantes
    )
    return _account(
        await pool.fetchrow(query, account_id, tenant_id, username, email_hash, password_hash)
    )


async def get_account_by_username(
    username: str, *, tenant_id: UUID, pool: asyncpg.Pool
) -> Account | None:
    """Compte portant cet identifiant, sans tenir compte de la casse."""
    query = f"SELECT {_COLUMNS} FROM users WHERE tenant_id = $1 AND lower(username) = lower($2)"  # noqa: S608
    return _account(await pool.fetchrow(query, tenant_id, username))


async def get_account_by_session(
    account_id: UUID, session_id: UUID, *, pool: asyncpg.Pool
) -> Account | None:
    """Compte de ce jeton, ou None s'il a été supprimé ou recréé depuis."""
    query = f"SELECT {_COLUMNS} FROM users WHERE id = $1 AND session_id = $2"  # noqa: S608
    return _account(await pool.fetchrow(query, account_id, session_id))


async def prune_once(value: str, *, pool: asyncpg.Pool) -> int | None:
    """Vide les comptes si `value` n'a pas déjà servi. Rend leur nombre, sinon None."""
    async with pool.acquire() as conn, conn.transaction():
        is_new = await conn.fetchval(
            "INSERT INTO users_prune_state (value) VALUES ($1) "
            "ON CONFLICT (singleton) DO UPDATE SET value = EXCLUDED.value, applied_at = now() "
            "WHERE users_prune_state.value <> EXCLUDED.value "
            "RETURNING true",
            value,
        )
        if not is_new:
            return None
        # Le premier admin garde un id fixe : sans ces retraits, les clés et les
        # applications de l'ancien compte ouvriraient celui qui sera recréé.
        await conn.execute("DELETE FROM api_keys WHERE user_id IN (SELECT id FROM users)")
        await conn.execute("DELETE FROM oauth_grants WHERE user_id IN (SELECT id FROM users)")
        return await conn.fetchval(
            "WITH gone AS (DELETE FROM users RETURNING 1) SELECT count(*) FROM gone"
        )


async def forget_prune(*, pool: asyncpg.Pool) -> None:
    """Oublie la dernière purge : la même valeur pourra resservir."""
    await pool.execute("DELETE FROM users_prune_state")
