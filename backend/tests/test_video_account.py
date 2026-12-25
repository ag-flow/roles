"""Compte montré sur chaque vidéo d'un travail : celui qui l'a vraiment téléchargée."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from typing import Any

import asyncpg
import httpx
import pytest

from role_builder.services import download_request
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_account_pace import _account, _channel
from tests.test_job_pace import _claim
from tests.test_jobs import _discover, _read, client  # noqa: F401


async def test_video_names_the_account_that_downloaded_it(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    accounts = [await _account(pool, None, None) for _ in range(2)]
    await _channel(client, "un")
    await _discover(pool, 1)
    job_id = str(await pool.fetchval("SELECT id FROM acquisition_requests"))

    async def shown() -> str | None:
        return (await _read(client, job_id))["videos"][0]["account_id"]

    assert await shown() is None
    first = await _claim(pool)
    assert first is not None
    await pool.execute("UPDATE scraping_jobs SET status = 'processing' WHERE id = $1", first["id"])
    assert await shown() == str(first["credentials_id"])

    # Remise en file : le compte de l'essai précédent ne dit rien du prochain.
    await pool.execute("UPDATE scraping_jobs SET status = 'pending' WHERE id = $1", first["id"])
    assert await shown() is None
    assert (await client.post(f"/api/jobs/{job_id}/cancel")).status_code == 200
    assert await shown() is None
    assert (await client.post(f"/api/jobs/{job_id}/resume")).status_code == 202
    second = await _claim(pool)
    assert second is not None
    assert {first["credentials_id"], second["credentials_id"]} == set(accounts)
    await pool.execute("UPDATE source_items SET status = 'transcribed'")
    assert await shown() == str(second["credentials_id"])

    # Révoqué : plus de nom à montrer, et surtout pas celui de l'essai précédent.
    await pool.execute("DELETE FROM user_credentials WHERE id = $1", second["credentials_id"])
    assert await shown() is None


async def test_account_with_an_unreadable_secret_is_not_credited(
    client: httpx.AsyncClient, pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _account(pool, None, None)
    await _channel(client, "un")
    await _discover(pool, 1)
    job = await _claim(pool)
    assert job is not None

    class _Store:
        async def read_secret_by_id(self, **_kwargs: Any) -> None:
            return None

    monkeypatch.setattr(download_request, "get_secret_store", _Store)
    source = {"id": job["source_id"], "platform": "youtube", "url": "https://youtu.be/v0"}
    await download_request.build_request(job, source, pool=pool)
    await pool.execute("UPDATE source_items SET status = 'transcribed'")

    job_id = str(await pool.fetchval("SELECT id FROM acquisition_requests"))
    assert (await _read(client, job_id))["videos"][0]["account_id"] is None
