"""Reprise d'un travail mis en pause, et révocation d'un compte qui a servi."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest

from role_builder.db_helpers.credentials import delete_credential
from role_builder.db_helpers.scraping_jobs import claim_next_pending_job
from role_builder.db_helpers.transcription_jobs import fail_items_with_dead_transcription_jobs
from role_builder.db_helpers.transcription_outcomes import db_store_result
from role_builder.services import scraper_orchestrator
from role_builder.services.event_handlers import handle_scraper_event
from role_builder.services.scraper_orchestrator import ScraperOrchestrator
from role_builder.services.transcription import assemblyai
from role_builder.services.transcription.transcriber import Transcriber
from tests.fake_assemblyai import FakeAssemblyAI
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_account_pace import _account
from tests.test_jobs import CHANNEL, _discover, _read, _set, _submit, client  # noqa: F401
from tests.transcription_helpers import add_key, remote, services  # noqa: F401


async def _post(client: httpx.AsyncClient, job_id: str, action: str) -> httpx.Response:
    return await client.post(f"/api/jobs/{job_id}/{action}")


async def _pause(client: httpx.AsyncClient, job_id: str) -> None:
    assert (await _post(client, job_id, "cancel")).status_code == 200


async def _unlimited_channel(client: httpx.AsyncClient, pool: asyncpg.Pool, videos: int) -> str:
    job_id = (await _submit(client, CHANNEL))["id"]
    await pool.execute("UPDATE sources SET rate_limit_jobs = NULL, rate_limit_period_s = NULL")
    await _discover(pool, videos)
    return job_id


async def _queued(pool: asyncpg.Pool) -> list[str]:
    rows = await pool.fetch(
        "SELECT i.platform_item_id FROM scraping_jobs j JOIN source_items i "
        "ON i.id = j.source_item_id WHERE j.status = 'pending' ORDER BY j.created_at"
    )
    return [row[0] for row in rows]


async def test_resumed_channel_downloads_only_what_was_left(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = await _unlimited_channel(client, pool, 5)
    await pool.execute(
        "UPDATE source_items SET published_at = "
        "now() - make_interval(days => right(platform_item_id, 1)::int)"
    )
    await _set(pool, "v0", "transcribed")
    await _set(pool, "v1", "failed", "vidéo privée")
    await _pause(client, job_id)

    response = await _post(client, job_id, "resume")

    assert response.status_code == 202, response.text
    assert (response.json()["status"], response.json()["error"]) == ("in_progress", None)
    assert await _queued(pool) == ["v2", "v3", "v4"]
    # Un double clic ne met pas la chaîne deux fois en file.
    again = await _post(client, job_id, "resume")
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "NOTHING_TO_RESUME")
    assert len(await _queued(pool)) == 3


async def test_channel_paused_and_resumed_keeps_its_pace(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 3)
    assert await claim_next_pending_job("test", pool=pool) is not None

    await _pause(client, job_id)
    await _post(client, job_id, "resume")

    assert await claim_next_pending_job("test", pool=pool) is None


async def test_search_paused_then_resumed_starts_again(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _pause(client, job_id)

    job = (await _post(client, job_id, "resume")).json()

    assert (job["status"], job["searching"]) == ("in_progress", True)
    await _discover(pool, 2)
    assert (await _read(client, job_id))["counts"]["total"] == 2
    assert len(await _queued(pool)) == 2


async def test_search_resumed_before_it_stopped_is_not_doubled(
    client: httpx.AsyncClient, pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    items = [{"id": "a", "url": "https://youtu.be/a", "title": "A"}]

    async def run_task(_payload: dict[str, Any]) -> Any:
        await _pause(client, job_id)
        assert (await _post(client, job_id, "resume")).status_code == 202
        yield {"type": "discovered", "total": 1, "items": items}
        yield {"type": "_exit", "returncode": 0}

    monkeypatch.setattr(scraper_orchestrator, "run_task", run_task)
    search = await claim_next_pending_job("test", pool=pool)
    assert search is not None
    await ScraperOrchestrator(pool=pool).process_one_job(search)

    commands = await pool.fetch("SELECT command, status FROM scraping_jobs ORDER BY created_at")
    assert [tuple(row) for row in commands] == [("discover", "done"), ("download", "pending")]


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """Retient la réponse du service jusqu'à `set` : la pause tombe à coup sûr pendant."""
    release = asyncio.Event()
    transcribe = assemblyai.transcribe

    async def slow(*args: Any, **kwargs: Any) -> dict[str, Any]:
        await release.wait()
        return await transcribe(*args, **kwargs)

    monkeypatch.setattr(assemblyai, "transcribe", slow)
    return release


async def _with_audio(
    client: httpx.AsyncClient, pool: asyncpg.Pool, folder: Path
) -> tuple[str, Path]:
    """Une vidéo dont l'audio attend sa transcription."""
    owner = await pool.fetchval("SELECT id FROM users")
    await add_key(pool, user=owner)
    job_id = await _unlimited_channel(client, pool, 1)
    download = await claim_next_pending_job("test", pool=pool)
    assert download is not None
    audio = folder / "v0.mp3"
    audio.write_bytes(b"son " * 10)
    event = {"type": "item_done", "item_id": "v0", "audio_path": str(audio)}
    await handle_scraper_event(event, download, pool=pool)
    await pool.execute("UPDATE scraping_jobs SET status = 'done'")
    return job_id, audio


@pytest.mark.parametrize("closed_while_paused", [False, True])
async def test_audio_still_there_is_not_downloaded_again(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    remote: FakeAssemblyAI,
    tmp_path: Path,
    closed_while_paused: bool,
) -> None:
    job_id, _ = await _with_audio(client, pool, tmp_path)
    if closed_while_paused:
        # Téléchargement fini juste après la pause : c'est le transcripteur qui le range.
        await pool.execute("UPDATE acquisition_requests SET status = 'cancelled'")
        await Transcriber(pool=pool).start_ready_jobs()
        assert await pool.fetchval("SELECT status FROM transcription_jobs") == "cancelled"
    else:
        await _pause(client, job_id)

    assert (await _post(client, job_id, "resume")).status_code == 202

    assert await _queued(pool) == []
    transcriber = Transcriber(pool=pool)
    await transcriber.start_ready_jobs()
    await transcriber.wait_running()
    assert (await _read(client, job_id))["status"] == "succeeded"


async def test_audio_swept_during_the_pause_is_downloaded_again(
    client: httpx.AsyncClient, pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    job_id, audio = await _with_audio(client, pool, tmp_path)
    await _pause(client, job_id)
    audio.unlink()

    await _post(client, job_id, "resume")

    assert await _queued(pool) == ["v0"]
    assert (await _read(client, job_id))["videos"][0]["step"] == "waiting"


async def test_transcription_running_through_the_pause_is_paid_once(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    remote: FakeAssemblyAI,
    tmp_path: Path,
    held: asyncio.Event,
) -> None:
    job_id, _ = await _with_audio(client, pool, tmp_path)
    transcriber = Transcriber(pool=pool)
    await transcriber.start_ready_jobs()

    await _pause(client, job_id)
    await _post(client, job_id, "resume")
    await transcriber.start_ready_jobs()
    held.set()
    await transcriber.wait_running()

    assert (await _read(client, job_id))["status"] == "succeeded"
    assert await pool.fetchval("SELECT count(*) FROM transcription_launches") == 1


async def test_pause_ends_by_itself_when_the_last_text_arrives(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    remote: FakeAssemblyAI,
    tmp_path: Path,
    held: asyncio.Event,
) -> None:
    job_id, _ = await _with_audio(client, pool, tmp_path)
    transcriber = Transcriber(pool=pool)
    await transcriber.start_ready_jobs()
    await _pause(client, job_id)

    held.set()
    await transcriber.wait_running()

    job = await _read(client, job_id)
    assert (job["status"], job["error"]) == ("succeeded", None)


async def test_pause_holds_while_a_video_is_left(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    remote: FakeAssemblyAI,
    tmp_path: Path,
    held: asyncio.Event,
) -> None:
    job_id, _ = await _with_audio(client, pool, tmp_path)
    await pool.execute(
        "INSERT INTO source_items (source_id, tenant_id, platform_item_id, status) "
        "SELECT source_id, tenant_id, 'reste', 'pending_download' FROM source_items"
    )
    transcriber = Transcriber(pool=pool)
    await transcriber.start_ready_jobs()
    await _pause(client, job_id)

    held.set()
    await transcriber.wait_running()

    job = await _read(client, job_id)
    assert (job["error"], job["counts"]["succeeded"]) == ("CANCELLED", 1)


@pytest.mark.parametrize(("key_status", "queued"), [("active", []), ("exhausted", ["v0"])])
async def test_text_already_asked_for_is_fetched_only_with_the_key_that_paid(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    remote: FakeAssemblyAI,
    tmp_path: Path,
    key_status: str,
    queued: list[str],
) -> None:
    job_id, audio = await _with_audio(client, pool, tmp_path)
    await _pause(client, job_id)
    audio.unlink()
    await pool.execute(
        "UPDATE transcription_jobs SET provider_job_id = 'faite', "
        "transcription_key_id = (SELECT id FROM user_transcription_keys)"
    )
    await pool.execute("UPDATE user_transcription_keys SET status = $1", key_status)

    await _post(client, job_id, "resume")

    assert await _queued(pool) == queued


async def test_long_pause_is_not_a_long_wait(
    client: httpx.AsyncClient, pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    job_id, _ = await _with_audio(client, pool, tmp_path)
    await _pause(client, job_id)
    await pool.execute("UPDATE transcription_jobs SET created_at = now() - interval '36 days'")
    await _post(client, job_id, "resume")

    transcriber = Transcriber(pool=pool)
    await transcriber.start_ready_jobs()
    await transcriber.wait_running()

    assert (await _read(client, job_id))["status"] == "succeeded"


async def test_video_retried_before_the_pause_is_not_failed_meanwhile(
    client: httpx.AsyncClient, pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    job_id, _ = await _with_audio(client, pool, tmp_path)
    await pool.execute(
        "INSERT INTO transcription_jobs "
        "(source_item_id, tenant_id, audio_path, worker_pool_id, status, created_at) "
        "SELECT source_item_id, tenant_id, audio_path, worker_pool_id, 'failed', "
        "now() - interval '1 hour' FROM transcription_jobs"
    )
    await _pause(client, job_id)

    assert await fail_items_with_dead_transcription_jobs(pool=pool) == 0

    await _post(client, job_id, "resume")
    assert (await _read(client, job_id))["videos"][0]["status"] == "in_progress"


async def test_final_failure_during_the_pause_is_not_paid_again(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    remote: FakeAssemblyAI,
    tmp_path: Path,
    held: asyncio.Event,
) -> None:
    job_id, _ = await _with_audio(client, pool, tmp_path)
    remote.error = "no spoken audio"
    transcriber = Transcriber(pool=pool)
    await transcriber.start_ready_jobs()
    await _pause(client, job_id)

    held.set()
    await transcriber.wait_running()

    job = await _read(client, job_id)
    assert (job["status"], job["counts"]["failed"]) == ("failed", 1)
    assert job["error"] != "CANCELLED"
    assert (await _post(client, job_id, "resume")).status_code == 409


async def test_failed_download_ends_the_pause_with_its_reason(
    client: httpx.AsyncClient, pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = await _unlimited_channel(client, pool, 1)

    async def run_task(_payload: dict[str, Any]) -> Any:
        await _pause(client, job_id)
        yield {"type": "item_failed", "item_id": "v0", "error": "vidéo privée"}
        yield {"type": "_exit", "returncode": 3}

    monkeypatch.setattr(scraper_orchestrator, "run_task", run_task)
    download = await claim_next_pending_job("test", pool=pool)
    assert download is not None
    await ScraperOrchestrator(pool=pool).process_one_job(download)

    job = await _read(client, job_id)
    assert (job["status"], job["error"]) == ("failed", "vidéo privée")
    assert (await _post(client, job_id, "retry")).status_code == 202


async def test_last_two_texts_arriving_together_end_the_pause(
    client: httpx.AsyncClient, pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    job_id, _ = await _with_audio(client, pool, tmp_path)
    await pool.execute(
        "INSERT INTO source_items (source_id, tenant_id, platform_item_id, status) "
        "SELECT source_id, tenant_id, 'v1', 'queued_transcription' FROM source_items"
    )
    await pool.execute(
        "INSERT INTO transcription_jobs "
        "(source_item_id, tenant_id, audio_path, worker_pool_id, status) "
        "SELECT i.id, i.tenant_id, 'x', 'shared_default', 'pending' "
        "FROM source_items i WHERE platform_item_id = 'v1'"
    )
    await _pause(client, job_id)
    ids = [row[0] for row in await pool.fetch("SELECT id FROM transcription_jobs")]

    async def store(transcription_id: UUID) -> None:
        async with pool.acquire() as conn, conn.transaction():
            await db_store_result(transcription_id, content={}, provider="p", cost_usd=0, conn=conn)

    await asyncio.gather(*(store(i) for i in ids))

    assert (await _read(client, job_id))["status"] == "succeeded"


async def test_job_of_someone_else_cannot_be_resumed(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _pause(client, job_id)
    await pool.execute("UPDATE acquisition_requests SET user_id = $1", uuid4())

    assert (await _post(client, job_id, "resume")).status_code == 404
    assert await pool.fetchval("SELECT status FROM acquisition_requests") == "cancelled"


async def test_account_that_has_served_can_be_revoked(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    revoked: UUID = await _account(pool, None, None)
    job_id = await _unlimited_channel(client, pool, 3)
    first = await claim_next_pending_job("test", pool=pool)
    assert first is not None and first["credentials_id"] == revoked

    await delete_credential(revoked, pool=pool)

    assert await pool.fetchval("SELECT count(*) FROM user_credentials") == 0
    assert (await _read(client, job_id))["status"] == "in_progress"
    other = await _account(pool, None, None)
    following = await claim_next_pending_job("test", pool=pool)
    assert following is not None and following["credentials_id"] == other
