"""Démarrage : purge des comptes à la demande, et refus d'une configuration ouverte."""

from __future__ import annotations

from uuid import uuid4

import asyncpg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from role_builder.auth.accounts import apply_prune
from tests.accounts_helpers import configure
from tests.services.acquisition.conftest import pool  # noqa: F401


async def _add_user(pool: asyncpg.Pool) -> None:  # noqa: F811
    await pool.execute(
        "INSERT INTO users (tenant_id, username, email_hash, password_hash) "
        "VALUES ($1, $2, $2, 'x')",
        uuid4(),
        uuid4().hex,
    )


async def _count(pool: asyncpg.Pool) -> int:  # noqa: F811
    return await pool.fetchval("SELECT count(*) FROM users")


async def test_prune_value_empties_the_accounts_only_once(pool: asyncpg.Pool) -> None:  # noqa: F811
    await _add_user(pool)
    await _add_user(pool)

    assert await apply_prune("2026-12-23", pool=pool) == 2
    await _add_user(pool)
    assert await apply_prune("2026-12-23", pool=pool) is None
    assert await _count(pool) == 1

    assert await apply_prune("2026-12-24", pool=pool) == 1
    assert await _count(pool) == 0


@pytest.mark.parametrize("value", ["", "false", " False "])
async def test_no_prune_without_a_request(pool: asyncpg.Pool, value: str) -> None:  # noqa: F811
    await _add_user(pool)

    assert await apply_prune(value, pool=pool) is None
    assert await _count(pool) == 1


async def test_flag_set_back_to_false_can_be_used_again(pool: asyncpg.Pool) -> None:  # noqa: F811
    await apply_prune("true", pool=pool)
    await apply_prune("false", pool=pool)
    await _add_user(pool)

    assert await apply_prune("true", pool=pool) == 1


@pytest.mark.parametrize(
    ("override", "name"),
    [
        ({"local_admin_secret": "court"}, "LOCAL_ADMIN_SECRET"),
        ({"email_hash_key": SecretStr("")}, "EMAIL_HASH_KEY"),
    ],
)
def test_startup_stops_on_a_missing_secret(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, override: dict[str, object], name: str
) -> None:
    configure(monkeypatch, **override)

    with pytest.raises(RuntimeError, match=name), client:
        pass
