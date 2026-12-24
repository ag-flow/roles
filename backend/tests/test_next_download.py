"""Heure du prochain téléchargement d'un travail : ce que le rythme permet."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from datetime import datetime

import asyncpg
import httpx

from role_builder.db_helpers.scraping_jobs import MAX_WAITING_AUDIOS
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_account_pace import _account
from tests.test_job_pace import _age, _claim, _set_pace
from tests.test_jobs import CHANNEL, _discover, _read, _submit, client  # noqa: F401


async def _wait_s(client: httpx.AsyncClient, pool: asyncpg.Pool, job_id: str) -> int | None:
    """Secondes avant le prochain téléchargement, à l'horloge de la base."""
    at = (await _read(client, job_id))["next_download_at"]
    if at is None:
        return None
    left = datetime.fromisoformat(at) - await pool.fetchval("SELECT now()")
    return round(left.total_seconds() / 10) * 10


async def test_next_download_follows_the_pace_of_the_channel(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job = await _submit(client, CHANNEL)
    assert job["next_download_at"] is None
    await _discover(pool, 3)
    assert await _wait_s(client, pool, job["id"]) == 0

    await _claim(pool)
    assert await _wait_s(client, pool, job["id"]) == 300
    assert (await client.get("/api/jobs")).json()[0]["next_download_at"] is not None
    await _age(pool, 100)
    assert await _wait_s(client, pool, job["id"]) == 200
    # Deux vidéos par période : la première prise n'en a consommé qu'une.
    await _set_pace(client, job["id"], 2, 300)
    assert await _wait_s(client, pool, job["id"]) == 0


async def test_next_download_waits_for_the_slowest_of_channel_and_account(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _account(pool, 2, 600)
    job = await _submit(client, CHANNEL)
    await _discover(pool, 3)
    await _claim(pool)

    # La recherche et la première vidéo ont pris les deux appels du compte.
    assert await _wait_s(client, pool, job["id"]) == 600


async def test_no_next_download_when_nothing_is_waiting_or_downloads_are_held(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job = await _submit(client, CHANNEL)
    await _discover(pool, 2)
    await pool.execute(
        "INSERT INTO transcription_jobs (source_item_id, tenant_id, audio_path, "
        "worker_pool_id, status) "
        "SELECT i.id, i.tenant_id, 'a', 'shared_default', 'pending' FROM source_items i, generate_series(1, $1) "
        "WHERE i.platform_item_id = 'v0'",
        MAX_WAITING_AUDIOS,
    )
    assert await _wait_s(client, pool, job["id"]) is None

    await pool.execute("DELETE FROM transcription_jobs")
    assert await _wait_s(client, pool, job["id"]) == 0
    await pool.execute("UPDATE scraping_jobs SET status = 'done'")
    assert await _wait_s(client, pool, job["id"]) is None
