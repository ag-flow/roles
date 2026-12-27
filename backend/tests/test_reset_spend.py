"""Remise à zéro, par la personne, de la dépense du mois d'une de ses clés."""

# ruff: noqa: F811 — la fixture `pool` est importée puis reçue en paramètre.
from __future__ import annotations

from uuid import UUID, uuid4

import asyncpg
import pytest

from role_builder.db_helpers.transcription_keys import increment_spend
from tests.accounts_helpers import FORM, api, configure
from tests.services.acquisition.conftest import pool  # noqa: F401


async def _key(pool: asyncpg.Pool, user_id: UUID) -> UUID:
    return await pool.fetchval(
        "INSERT INTO user_transcription_keys "
        "(tenant_id, user_id, provider, status, monthly_cap_usd, current_month_spend_usd, priority) "
        "SELECT tenant_id, $1, 'assemblyai', 'active', 5, 4.5, 1 FROM users LIMIT 1 RETURNING id",
        user_id,
    )


async def test_reset_empties_the_spend_of_this_key_only(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as http:
        token = (await http.post("/api/auth/bootstrap", json=FORM)).json()["access_token"]
        http.headers["Authorization"] = f"Bearer {token}"
        me = await pool.fetchval("SELECT id FROM users")
        key, other_key = await _key(pool, me), await _key(pool, me)
        someone_else = await _key(pool, uuid4())

        done = await http.post(f"/api/transcription-keys/{key}/reset-spend")
        refused = await http.post(f"/api/transcription-keys/{someone_else}/reset-spend")

    assert done.status_code == 200, done.text
    # Le plafond n'est pas touché : seule la dépense comptée repart de zéro.
    assert (done.json()["current_month_spend_usd"], done.json()["monthly_cap_usd"]) == (0, 5)
    assert refused.status_code == 404
    rows = await pool.fetch("SELECT id, current_month_spend_usd AS spend FROM user_transcription_keys")
    assert {row["id"]: row["spend"] for row in rows} == {key: 0, other_key: 4.5, someone_else: 4.5}


async def test_spend_of_a_key_deleted_meanwhile_is_ignored(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        assert await increment_spend(uuid4(), 0.2, conn=conn) == 0
