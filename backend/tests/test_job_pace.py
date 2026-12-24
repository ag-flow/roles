"""Rythme de téléchargement d'une chaîne : défaut, application et réglage."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from typing import Any

import asyncpg
import httpx
import pytest

from role_builder.db_helpers.scraping_jobs import claim_next_pending_job, requeue_stale_jobs
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_jobs import CHANNEL, _discover, _read, _submit, client  # noqa: F401


async def _claim(pool: asyncpg.Pool) -> dict[str, Any] | None:
    return await claim_next_pending_job("test", pool=pool)


async def _age(pool: asyncpg.Pool, seconds: int) -> None:
    await pool.execute(
        "UPDATE scraping_jobs SET claimed_at = claimed_at - $1 * interval '1 second'", seconds
    )
    await pool.execute(
        "UPDATE account_calls SET called_at = called_at - $1 * interval '1 second'", seconds
    )


async def _set_pace(
    client: httpx.AsyncClient, job_id: str, jobs: int | None, period_s: int | None
) -> httpx.Response:
    return await client.patch(
        f"/api/jobs/{job_id}", json={"rate_limit_jobs": jobs, "rate_limit_period_s": period_s}
    )


async def test_channel_downloads_one_video_every_five_minutes_by_default(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job = await _submit(client, CHANNEL)
    await _discover(pool, 3)

    assert (job["rate_limit_jobs"], job["rate_limit_period_s"]) == (1, 300)
    assert await _claim(pool) is not None
    assert await _claim(pool) is None
    await _age(pool, 299)
    assert await _claim(pool) is None
    await _age(pool, 2)
    assert await _claim(pool) is not None
    assert await _claim(pool) is None


async def test_each_channel_follows_its_own_pace(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _submit(client, CHANNEL)
    await _discover(pool, 2)
    first = await _claim(pool)
    await _submit(client, "https://www.youtube.com/@autre")
    await _discover(pool, 2)

    second = await _claim(pool)

    assert first is not None and second is not None
    assert first["source_id"] != second["source_id"]
    assert await _claim(pool) is None


async def test_single_video_is_never_slowed_down(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client))["id"]
    await _discover(pool, 1)
    claimed = await _claim(pool)
    assert claimed is not None
    await pool.execute("UPDATE scraping_jobs SET status = 'failed'")
    await pool.execute("UPDATE source_items SET status = 'failed'")

    await client.post(f"/api/jobs/{job_id}/retry")

    assert await _claim(pool) is not None


async def test_restart_does_not_download_faster(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _submit(client, CHANNEL)
    await _discover(pool, 2)
    await _claim(pool)

    await requeue_stale_jobs(pool=pool)

    assert await _claim(pool) is None


async def test_pace_can_be_changed_and_removed(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 5)

    changed = await _set_pace(client, job_id, 2, 3600)

    assert changed.status_code == 200, changed.text
    assert (changed.json()["rate_limit_jobs"], changed.json()["rate_limit_period_s"]) == (2, 3600)
    assert [await _claim(pool) is not None for _ in range(3)] == [True, True, False]

    await _set_pace(client, job_id, None, None)
    assert (await _read(client, job_id))["rate_limit_jobs"] is None
    assert [await _claim(pool) is not None for _ in range(3)] == [True, True, True]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"rate_limit_jobs": 1},
        {"rate_limit_jobs": 1, "rate_limit_period_s": None},
        {"rate_limit_jobs": 0, "rate_limit_period_s": 300},
        {"rate_limit_jobs": 1, "rate_limit_period_s": 59},
        {"rate_limit_jobs": 1, "rate_limit_period_s": 300, "url": "https://youtu.be/x"},
    ],
)
async def test_unusable_pace_is_refused(client: httpx.AsyncClient, body: dict[str, Any]) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]

    assert (await client.patch(f"/api/jobs/{job_id}", json=body)).status_code == 422
    assert (await _read(client, job_id))["rate_limit_jobs"] == 1


async def test_pace_of_someone_else_is_out_of_reach(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await pool.execute("UPDATE acquisition_requests SET user_id = gen_random_uuid()")

    assert (await _set_pace(client, job_id, 9, 60)).status_code == 404
    assert await pool.fetchval("SELECT rate_limit_jobs FROM sources") == 1


async def test_every_video_of_a_big_channel_is_taken(
    pool: asyncpg.Pool, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from role_builder.services.acquisition import selection

    asked: list[int | None] = []

    async def spy(*_args: Any, limit: int | None, **_kwargs: Any) -> list[dict[str, Any]]:
        asked.append(limit)
        return []

    monkeypatch.setattr(selection.source_items_helper, "list_items_by_source", spy)
    await _submit(client, CHANNEL)
    await _discover(pool, 1)

    assert asked == [None]


async def test_channel_cancelled_while_its_videos_are_queued_stays_cancelled(
    pool: asyncpg.Pool, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from role_builder.services.acquisition import admin, auto_select

    enqueue = auto_select.apply_selection
    await _submit(client, CHANNEL)
    key = await pool.fetchval("SELECT request_key FROM acquisition_requests")

    async def cancelled_meanwhile(**kwargs: Any) -> dict[str, int]:
        await admin.cancel_request(key, None, pool=pool)
        return await enqueue(**kwargs)

    monkeypatch.setattr(auto_select, "apply_selection", cancelled_meanwhile)
    await _discover(pool, 3)

    assert await pool.fetchval("SELECT status FROM acquisition_requests") == "cancelled"
    assert await _claim(pool) is None
