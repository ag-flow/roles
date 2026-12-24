"""Arrêt d'un travail par la personne qui l'a envoyé."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from uuid import uuid4

import asyncpg
import httpx

from role_builder.db_helpers.scraping_jobs import claim_next_pending_job
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_jobs import CHANNEL, _discover, _read, _set, _submit, client  # noqa: F401


async def test_cancelled_channel_downloads_nothing_more_and_keeps_its_texts(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 3)
    await _set(pool, "v0", "transcribed")

    response = await client.post(f"/api/jobs/{job_id}/cancel")

    assert response.status_code == 200, response.text
    assert (response.json()["status"], response.json()["error"]) == ("failed", "CANCELLED")
    assert await claim_next_pending_job("test", pool=pool) is None
    videos = (await _read(client, job_id))["videos"]
    assert sorted(v["status"] for v in videos) == ["failed", "failed", "succeeded"]


async def test_finished_or_cancelled_job_cannot_be_cancelled(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client))["id"]
    await _discover(pool, 1)
    await _set(pool, "v0", "transcribed")

    refused = await client.post(f"/api/jobs/{job_id}/cancel")

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "NOTHING_TO_CANCEL"
    assert (await _read(client, job_id))["status"] == "succeeded"


async def test_job_of_someone_else_cannot_be_cancelled(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await pool.execute("UPDATE acquisition_requests SET user_id = $1", uuid4())

    assert (await client.post(f"/api/jobs/{job_id}/cancel")).status_code == 404
    assert await pool.fetchval("SELECT status FROM acquisition_requests") == "discovering"


async def test_transcript_without_owner_is_not_readable_with_a_key(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _submit(client)
    await _discover(pool, 1)
    video_id = await pool.fetchval("SELECT id FROM source_items")
    await pool.execute("UPDATE acquisition_requests SET user_id = NULL")

    assert (await client.get(f"/api/results/{video_id}")).status_code == 404
