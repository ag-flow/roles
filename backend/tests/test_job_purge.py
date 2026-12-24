"""Purge définitive d'un travail par la personne qui l'a envoyé."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import pytest

from role_builder.config import settings
from role_builder.db_helpers.scraping_jobs import claim_next_pending_job
from role_builder.main import app
from role_builder.services.download_request import audio_prefix
from role_builder.services.transcription import assemblyai
from tests.accounts_helpers import FORM, api, configure
from tests.results_helpers import TENANT_ID, insert_result
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_jobs import CHANNEL, _discover, _set, _submit

TABLES = (
    "acquisition_requests",
    "sources",
    "source_items",
    "scraping_jobs",
    "transcription_jobs",
    "transcription_results",
)


@pytest.fixture
async def client(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AsyncIterator[httpx.AsyncClient]:
    """La personne, connectée à l'écran."""
    configure(monkeypatch)
    monkeypatch.setattr(settings, "audio_volume_dir", str(tmp_path))
    async with api(pool, monkeypatch) as http:
        token = (await http.post("/api/auth/bootstrap", json=FORM)).json()["access_token"]
        http.headers["Authorization"] = f"Bearer {token}"
        yield http


async def _transcription(pool: asyncpg.Pool, item: str, status: str) -> Any:
    return await pool.fetchval(
        "INSERT INTO transcription_jobs "
        "(source_item_id, tenant_id, audio_path, worker_pool_id, status) "
        "SELECT id, tenant_id, '/x.mp3', 'shared_default', $2 FROM source_items "
        "WHERE platform_item_id = $1 RETURNING id",
        item,
        status,
    )


async def _finished(client: httpx.AsyncClient, pool: asyncpg.Pool, folder: Path) -> str:
    """Une chaîne de deux vidéos transcrites, dont un audio est resté."""
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 2)
    source = await pool.fetchval(
        "SELECT source_id FROM acquisition_requests WHERE id = $1::uuid", job_id
    )
    for row in await pool.fetch(
        "SELECT id, platform_item_id AS name FROM source_items WHERE source_id = $1", source
    ):
        await pool.execute("UPDATE source_items SET status = 'transcribed' WHERE id = $1", row["id"])
        await pool.execute(
            "INSERT INTO transcription_jobs "
            "(source_item_id, tenant_id, audio_path, worker_pool_id, status) "
            "VALUES ($1, $2, '/x.mp3', 'shared_default', 'done')",
            row["id"],
            TENANT_ID,
        )
        await insert_result(pool, row["id"], created_at=datetime.now(UTC))
    await pool.execute("UPDATE scraping_jobs SET status = 'done' WHERE source_id = $1", source)
    audio = folder / audio_prefix(TENANT_ID, source) / "v0.mp3"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"son")
    return job_id


def _audios(folder: Path) -> list[Path]:
    return list(folder.rglob("*.mp3"))


async def _counts(pool: asyncpg.Pool) -> dict[str, int]:
    return {table: await pool.fetchval(f"SELECT count(*) FROM {table}") for table in TABLES}


async def test_purge_removes_everything_of_this_job_and_nothing_else(
    client: httpx.AsyncClient, pool: asyncpg.Pool, tmp_path: Path
) -> None:
    kept = await _finished(client, pool, tmp_path)
    before = await _counts(pool)
    purged = await _finished(client, pool, tmp_path)

    response = await client.delete(f"/api/jobs/{purged}")

    assert response.status_code == 204, response.text
    assert await _counts(pool) == before
    assert len(_audios(tmp_path)) == 1
    assert (await client.get(f"/api/jobs/{purged}")).status_code == 404
    assert (await client.get(f"/api/jobs/{kept}")).status_code == 200
    assert (await client.delete(f"/api/jobs/{purged}")).status_code == 404


async def test_running_job_is_refused(client: httpx.AsyncClient, pool: asyncpg.Pool) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 2)

    response = await client.delete(f"/api/jobs/{job_id}")

    assert (response.status_code, response.json()["detail"]["code"]) == (409, "JOB_BUSY")
    assert (await client.get(f"/api/jobs/{job_id}")).status_code == 200


async def test_paused_job_is_purged_once_its_download_is_over(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 2)
    job = await claim_next_pending_job("test", pool=pool)
    assert job is not None
    await pool.execute("UPDATE scraping_jobs SET status = 'processing' WHERE id = $1", job["id"])
    await client.post(f"/api/jobs/{job_id}/cancel")

    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 409
    await pool.execute("UPDATE scraping_jobs SET status = 'done' WHERE id = $1", job["id"])
    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 204


async def test_transcription_still_running_is_not_thrown_away(
    client: httpx.AsyncClient, pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """En pause, elle continue et sera facturée : la purger fausserait la dépense."""
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 1)
    await pool.execute("UPDATE scraping_jobs SET status = 'done'")
    await _set(pool, "v0", "transcribing")
    running = await _transcription(pool, "v0", "claimed")
    await client.post(f"/api/jobs/{job_id}/cancel")
    transcriber = SimpleNamespace(running_jobs=[running])
    monkeypatch.setattr(app.state, "transcriber", transcriber, raising=False)

    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 409
    transcriber.running_jobs = []
    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 204


async def test_failed_search_can_be_purged(client: httpx.AsyncClient, pool: asyncpg.Pool) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await pool.execute("UPDATE scraping_jobs SET status = 'failed'")
    await pool.execute("UPDATE acquisition_requests SET status = 'failed'")

    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 204
    assert (await client.get("/api/jobs")).json() == []


async def test_job_of_someone_else_is_unknown(
    client: httpx.AsyncClient, pool: asyncpg.Pool, tmp_path: Path
) -> None:
    job_id = await _finished(client, pool, tmp_path)
    await pool.execute("UPDATE acquisition_requests SET user_id = $1", uuid4())

    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 404
    assert await pool.fetchval("SELECT count(*) FROM transcription_results") == 2


async def test_api_key_cannot_purge(
    client: httpx.AsyncClient, pool: asyncpg.Pool, tmp_path: Path
) -> None:
    job_id = await _finished(client, pool, tmp_path)
    key = (await client.post("/api/api-keys", json={"name": "k"})).json()["key"]

    response = await client.delete(
        f"/api/jobs/{job_id}", headers={"Authorization": f"Bearer {key}"}
    )

    assert response.status_code == 403
    assert (await client.get(f"/api/jobs/{job_id}")).status_code == 200


async def test_audio_that_cannot_be_deleted_does_not_fail_the_purge(
    client: httpx.AsyncClient, pool: asyncpg.Pool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = await _finished(client, pool, tmp_path)

    def refuse(_: Path) -> None:
        raise PermissionError("lecture seule")

    monkeypatch.setattr("role_builder.services.jobs.shutil.rmtree", refuse)

    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 204
    assert (await client.get("/api/jobs")).json() == []


async def test_retry_waits_for_a_purge_under_way(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    """Sans le même ordre de verrous, l'un des deux échouerait sur un interblocage."""
    job_id = (await _submit(client, CHANNEL))["id"]
    await pool.execute("UPDATE scraping_jobs SET status = 'failed'")
    await pool.execute("UPDATE acquisition_requests SET status = 'failed'")
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT 1 FROM acquisition_requests FOR UPDATE")
        retry = asyncio.create_task(client.post(f"/api/jobs/{job_id}/retry"))
        for _ in range(250):
            if await pool.fetchval(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE wait_event_type = 'Lock' AND datname = current_database()"
            ):
                break
            await asyncio.sleep(0.02)
        else:
            pytest.fail("la relance n'attend pas la purge")
        await conn.execute("SET LOCAL lock_timeout = '2s'")
        await conn.execute("DELETE FROM acquisition_requests")
        await conn.execute("DELETE FROM sources")

    assert (await retry).status_code in (404, 409)


async def test_transcription_paid_but_never_read_is_counted(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    """Le service la facturera ; seul ce job, supprimé ici, en gardait la trace."""
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 1)
    await pool.execute("UPDATE scraping_jobs SET status = 'done'")
    await pool.execute("UPDATE source_items SET duration_s = 7200")
    await _set(pool, "v0", "transcribing")
    running = await _transcription(pool, "v0", "claimed")
    key = await pool.fetchval(
        "INSERT INTO user_transcription_keys (tenant_id, user_id, provider, status, priority, current_month_spend_usd) "
        "SELECT tenant_id, user_id, 'assemblyai', 'active', 1, 1 FROM acquisition_requests RETURNING id"
    )
    await pool.execute(
        "UPDATE transcription_jobs SET provider_job_id = 'p1', transcription_key_id = $2 "
        "WHERE id = $1",
        running,
        key,
    )
    await client.post(f"/api/jobs/{job_id}/cancel")

    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 204
    spent = await pool.fetchval("SELECT current_month_spend_usd FROM user_transcription_keys")
    assert float(spent) == pytest.approx(1 + 2 * assemblyai.MAX_USD_PER_HOUR, abs=0.001)
