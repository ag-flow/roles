"""Numéro d'un compte de réseau social : son nom quand il n'a pas de libellé."""

# ruff: noqa: F811 — la fixture `pool` est importée puis reçue en paramètre.
from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import asyncpg

from role_builder.db_helpers.credentials import list_credentials
from tests.services.acquisition.conftest import (  # noqa: F401
    MIGRATIONS_DIR,
    insert_active_credential,
    pool,
)


async def _numbers(pool: asyncpg.Pool, owner: UUID) -> dict[UUID, int]:
    rows = await list_credentials(user_id=owner, pool=pool)
    return {row["id"]: row["number"] for row in rows}


async def test_revoking_an_account_does_not_rename_the_others(pool: asyncpg.Pool) -> None:
    owner = uuid4()
    await insert_active_credential(pool, platform="youtube", user_id=uuid4())
    first, second = [
        await insert_active_credential(pool, platform="youtube", user_id=owner) for _ in range(2)
    ]
    other = await insert_active_credential(pool, platform="tiktok", user_id=owner)
    assert await _numbers(pool, owner) == {first: 1, second: 2, other: 1}

    await pool.execute("DELETE FROM user_credentials WHERE id = $1", first)
    third = await insert_active_credential(pool, platform="youtube", user_id=owner)

    assert await _numbers(pool, owner) == {second: 2, third: 3, other: 1}


async def test_known_accounts_are_numbered_from_the_oldest(pool: asyncpg.Pool) -> None:
    owner = uuid4()
    accounts = [
        await insert_active_credential(pool, platform="youtube", user_id=owner) for _ in range(3)
    ]
    await pool.execute("ALTER TABLE user_credentials DROP COLUMN number")
    sql = (MIGRATIONS_DIR / "0034_account_errors_and_numbers.sql").read_text(encoding="utf-8")

    await pool.execute(sql)
    await pool.execute("DELETE FROM user_credentials WHERE id = $1", accounts[0])
    await pool.execute(sql)

    assert await _numbers(pool, owner) == {accounts[1]: 2, accounts[2]: 3}


async def test_two_accounts_never_share_a_number(pool: asyncpg.Pool) -> None:
    owner = uuid4()
    first = await insert_active_credential(pool, platform="youtube", user_id=owner)

    async with pool.acquire() as conn:
        # Un ajout simultané, pas encore validé, a déjà pris le numéro 2.
        async with conn.transaction():
            await conn.execute("UPDATE user_credentials SET number = 2 WHERE id = $1", first)
            adding = asyncio.create_task(
                insert_active_credential(pool, platform="youtube", user_id=owner)
            )
            await asyncio.sleep(0.5)
    second = await adding

    assert await _numbers(pool, owner) == {first: 2, second: 3}
