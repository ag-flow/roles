"""Tests de la lecture d'un résultat par id (cadrage V3, décision 7)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import asyncpg
import pytest

from role_builder.config import settings
from role_builder.services.acquisition.errors import AcquisitionError
from role_builder.services.acquisition.result import get_result
from tests.results_helpers import TENANT_ID, insert_result, seed_item

NOW = datetime(2031, 3, 31, 12, tzinfo=UTC)
YESTERDAY = NOW - timedelta(days=1)
PIVOT = {"schema_version": "1.0", "segments": [{"id": 0, "text": "bonjour"}]}


@pytest.fixture(autouse=True)
def _retention(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "result_retention_days", 30)


async def test_available_result_is_succeeded_with_the_whole_pivot(pool: asyncpg.Pool) -> None:
    item_id = await seed_item(pool)
    await insert_result(pool, item_id, created_at=YESTERDAY, content=PIVOT)

    result = await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert result.status == "succeeded"
    # Un objet, pas une chaîne : asyncpg rend le jsonb sous forme de texte.
    assert result.result == PIVOT
    assert result.created_at == YESTERDAY
    assert result.expires_at == YESTERDAY + timedelta(days=30)
    assert result.error is None


async def test_result_is_readable_twice(pool: asyncpg.Pool) -> None:
    item_id = await seed_item(pool)
    await insert_result(pool, item_id, created_at=YESTERDAY, content=PIVOT)

    first = await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)
    second = await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert first == second


async def test_expires_at_follows_configured_retention(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "result_retention_days", 7)
    item_id = await seed_item(pool)
    await insert_result(pool, item_id, created_at=YESTERDAY)

    result = await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert result.expires_at == YESTERDAY + timedelta(days=7)


async def test_latest_result_wins_after_retry(pool: asyncpg.Pool) -> None:
    item_id = await seed_item(pool)
    await insert_result(pool, item_id, created_at=YESTERDAY, content={"essai": 2})
    await insert_result(
        pool, item_id, created_at=YESTERDAY - timedelta(days=1), content={"essai": 1}
    )

    result = await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert result.result == {"essai": 2}


@pytest.mark.parametrize("status", ["pending_download", "queued_transcription", "transcribing"])
async def test_unfinished_item_is_in_progress(pool: asyncpg.Pool, status: str) -> None:
    item_id = await seed_item(pool, status=status)

    result = await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert result.status == "in_progress"
    assert result.result is None


async def test_retry_in_progress_does_not_serve_the_previous_result(pool: asyncpg.Pool) -> None:
    item_id = await seed_item(pool, status="pending_download")
    await insert_result(pool, item_id, created_at=YESTERDAY)

    result = await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert result.status == "in_progress"
    assert result.result is None


async def test_failed_item_is_failed_with_its_error(pool: asyncpg.Pool) -> None:
    item_id = await seed_item(pool, status="failed", error="vidéo privée")

    result = await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert (result.status, result.error) == ("failed", "vidéo privée")


async def _cancel_request_of(pool: asyncpg.Pool, item_id: UUID) -> None:
    await pool.execute(
        "INSERT INTO acquisition_requests "
        "(request_key, tenant_id, submitted_by, kind, source_id, status) "
        "SELECT 'annulee', tenant_id, 'test', 'scrape', source_id, 'cancelled' "
        "FROM source_items WHERE id = $1",
        item_id,
    )


async def test_unfinished_item_of_a_cancelled_request_is_failed(pool: asyncpg.Pool) -> None:
    """Rien n'arrivera plus : `in_progress` ferait interroger sans fin."""
    item_id = await seed_item(pool, status="queued_transcription")
    await _cancel_request_of(pool, item_id)

    result = await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert (result.status, result.error) == ("failed", "CANCELLED")


async def test_finished_item_of_a_cancelled_request_stays_readable(pool: asyncpg.Pool) -> None:
    item_id = await seed_item(pool)
    await insert_result(pool, item_id, created_at=YESTERDAY, content=PIVOT)
    await _cancel_request_of(pool, item_id)

    result = await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert (result.status, result.result) == ("succeeded", PIVOT)


async def test_result_past_retention_is_expired_before_purge(pool: asyncpg.Pool) -> None:
    """La ligne existe encore en base : la rétention vaut quand même."""
    item_id = await seed_item(pool)
    await insert_result(pool, item_id, created_at=NOW - timedelta(days=30, seconds=1))

    with pytest.raises(AcquisitionError) as excinfo:
        await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert excinfo.value.code == "RESULT_EXPIRED"


async def test_transcribed_item_without_result_is_expired(pool: asyncpg.Pool) -> None:
    item_id = await seed_item(pool)

    with pytest.raises(AcquisitionError) as excinfo:
        await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert excinfo.value.code == "RESULT_EXPIRED"


async def test_unknown_item_is_refused(pool: asyncpg.Pool) -> None:
    with pytest.raises(AcquisitionError) as excinfo:
        await get_result(uuid4(), tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert excinfo.value.code == "UNKNOWN_ITEM"


async def test_item_of_another_tenant_is_unknown(pool: asyncpg.Pool) -> None:
    other = uuid4()
    item_id = await seed_item(pool, tenant_id=other)
    await insert_result(pool, item_id, created_at=YESTERDAY, tenant_id=other)

    with pytest.raises(AcquisitionError) as excinfo:
        await get_result(item_id, tenant_id=TENANT_ID, now=NOW, pool=pool)

    assert excinfo.value.code == "UNKNOWN_ITEM"
