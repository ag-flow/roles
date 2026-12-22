"""Tests d'intégration de la migration 0014 (table de résultat partitionnée).

Les jours utilisés sont en 2020 et 2031 : la migration crée des partitions
autour de la date RÉELLE du run, un jour proche d'aujourd'hui rendrait le test
dépendant de l'horloge.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import asyncpg

from tests.results_helpers import insert_result, seed_item
from tests.services.acquisition.conftest import pool  # noqa: F401

DAY = date(2031, 3, 10)
NOON = datetime(2031, 3, 10, 12, tzinfo=UTC)


async def _partition_of(pool: asyncpg.Pool, result_id: UUID) -> str:  # noqa: F811
    return await pool.fetchval(
        "SELECT tableoid::regclass::text FROM transcription_results WHERE id = $1", result_id
    )


async def test_migration_creates_partitions_for_the_coming_week(
    pool: asyncpg.Pool,  # noqa: F811
) -> None:
    today = await pool.fetchval("SELECT (now() AT TIME ZONE 'UTC')::date")
    for offset in range(8):
        name = f"transcription_results_{today + timedelta(days=offset):%Y%m%d}"
        assert await pool.fetchval("SELECT to_regclass($1)", name) is not None, name


async def test_insert_without_daily_partition_lands_in_default(
    pool: asyncpg.Pool,  # noqa: F811
) -> None:
    """Backend arrêté trop longtemps : une transcription payée n'est pas perdue."""
    result_id = await insert_result(pool, await seed_item(pool), created_at=NOON)

    assert await _partition_of(pool, result_id) == "transcription_results_default"


async def test_ensure_partition_creates_then_reports_existing(
    pool: asyncpg.Pool,  # noqa: F811
) -> None:
    sql = "SELECT ensure_transcription_results_partition($1)"
    assert await pool.fetchval(sql, DAY) is True
    assert await pool.fetchval(sql, DAY) is False

    result_id = await insert_result(pool, await seed_item(pool), created_at=NOON)
    assert await _partition_of(pool, result_id) == "transcription_results_20310310"


async def test_partition_bounds_are_utc_whatever_the_session_timezone(
    pool: asyncpg.Pool,  # noqa: F811
) -> None:
    async with pool.acquire() as conn:
        await conn.execute("SET TIME ZONE 'Pacific/Auckland'")
        await conn.fetchval("SELECT ensure_transcription_results_partition($1)", DAY)
        await conn.execute("RESET TIME ZONE")
    item_id = await seed_item(pool)
    first = datetime(2031, 3, 10, tzinfo=UTC)
    inside = await insert_result(pool, item_id, created_at=first)
    outside = await insert_result(pool, item_id, created_at=first - timedelta(seconds=1))

    assert await _partition_of(pool, inside) == "transcription_results_20310310"
    assert await _partition_of(pool, outside) == "transcription_results_default"


async def test_ensure_partition_skips_day_already_in_default(
    pool: asyncpg.Pool,  # noqa: F811
) -> None:
    """PostgreSQL refuserait la partition : on rend False au lieu de lever."""
    result_id = await insert_result(pool, await seed_item(pool), created_at=NOON)

    created = await pool.fetchval("SELECT ensure_transcription_results_partition($1)", DAY)

    assert created is False
    assert await _partition_of(pool, result_id) == "transcription_results_default"


async def test_deleting_an_item_deletes_its_results(pool: asyncpg.Pool) -> None:  # noqa: F811
    item_id = await seed_item(pool)
    await insert_result(pool, item_id, created_at=NOON)

    await pool.execute("DELETE FROM source_items WHERE id = $1", item_id)

    assert await pool.fetchval("SELECT count(*) FROM transcription_results") == 0


async def test_content_keeps_the_whole_pivot(pool: asyncpg.Pool) -> None:  # noqa: F811
    pivot = {"segments": [{"text": "é", "words": [{"word": "é", "start": 0.5}]}]}
    result_id = await insert_result(pool, await seed_item(pool), created_at=NOON, content=pivot)
    raw = await pool.fetchval("SELECT content FROM transcription_results WHERE id = $1", result_id)
    assert json.loads(raw) == pivot
