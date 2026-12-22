"""Tests du cycle de vie des partitions de résultat (création, rétention)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import asyncpg
import pytest

from role_builder.config import settings
from role_builder.services.result_retention import ensure_partitions, purge_expired_results
from tests.results_helpers import insert_result, seed_item
from tests.services.acquisition.conftest import pool  # noqa: F401

NOW = datetime(2020, 12, 31, 12, tzinfo=UTC)


async def _exists(pool: asyncpg.Pool, day: str) -> bool:  # noqa: F811
    return await pool.fetchval("SELECT to_regclass($1)", f"transcription_results_{day}") is not None


async def test_ensure_partitions_covers_today_and_days_ahead_once(
    pool: asyncpg.Pool,  # noqa: F811
) -> None:
    today = date(2031, 3, 10)

    assert await ensure_partitions(today=today, days_ahead=2, pool=pool) == 3
    assert await ensure_partitions(today=today, days_ahead=2, pool=pool) == 0
    assert await _exists(pool, "20310312")
    assert not await _exists(pool, "20310313")


async def test_purge_drops_only_fully_expired_partitions(
    pool: asyncpg.Pool,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rétention 30 j à midi : le 1er décembre est à moitié valide, il reste."""
    monkeypatch.setattr(settings, "result_retention_days", 30)
    await ensure_partitions(today=date(2020, 11, 30), days_ahead=1, pool=pool)

    assert await purge_expired_results(now=NOW, pool=pool) == 1
    assert not await _exists(pool, "20201130")
    assert await _exists(pool, "20201201")


async def test_retention_is_configurable(
    pool: asyncpg.Pool,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "result_retention_days", 7)
    await ensure_partitions(today=date(2020, 12, 23), days_ahead=1, pool=pool)

    assert await purge_expired_results(now=NOW, pool=pool) == 1
    assert not await _exists(pool, "20201223")
    assert await _exists(pool, "20201224")


async def test_purge_deletes_expired_rows_from_default_partition(
    pool: asyncpg.Pool,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "result_retention_days", 30)
    item_id = await seed_item(pool)
    limit = NOW - timedelta(days=30)
    await insert_result(pool, item_id, created_at=limit - timedelta(seconds=1))
    kept = await insert_result(pool, item_id, created_at=limit)

    await purge_expired_results(now=NOW, pool=pool)

    rows = await pool.fetch("SELECT id FROM transcription_results")
    assert [r["id"] for r in rows] == [kept]
