"""Travaux : soumission par l'API, statuts du cadrage V3, isolation entre personnes."""

# ruff: noqa: F811 — la fixture `pool` est importée puis reçue en paramètre.
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest

from role_builder.db_helpers.scraping_jobs import (
    MAX_WAITING_AUDIOS,
    claim_next_pending_job,
    mark_job_failed,
)
from role_builder.services.event_handlers import handle_scraper_event
from tests.accounts_helpers import FORM, api, configure
from tests.services.acquisition.conftest import insert_active_credential, pool  # noqa: F401

VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
CHANNEL = "https://www.youtube.com/@chaine"


@pytest.fixture
async def client(
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[httpx.AsyncClient]:
    """Client connecté avec une clé d'API, comme le ferait un programme."""
    configure(monkeypatch)
    async with api(pool, monkeypatch) as http:
        token = (await http.post("/api/auth/bootstrap", json=FORM)).json()["access_token"]
        created = await http.post(
            "/api/api-keys", json={"name": "test"}, headers={"Authorization": f"Bearer {token}"}
        )
        http.headers["Authorization"] = f"Bearer {created.json()['key']}"
        yield http


async def _submit(client: httpx.AsyncClient, url: str = VIDEO) -> dict[str, Any]:
    response = await client.post("/api/jobs", json={"url": url})
    assert response.status_code == 202, response.text
    return response.json()


async def _discover(pool: asyncpg.Pool, count: int) -> None:
    """Joue la réponse du téléchargeur à la demande d'énumération."""
    job = await claim_next_pending_job("test", pool=pool)
    assert job is not None and job["command"] == "discover"
    items = [
        {"id": f"v{n}", "url": f"https://youtu.be/v{n}", "title": f"T{n}"} for n in range(count)
    ]
    await handle_scraper_event({"type": "discovered", "items": items}, job, pool=pool)
    await pool.execute("UPDATE scraping_jobs SET status = 'done' WHERE id = $1", job["id"])


async def _set(pool: asyncpg.Pool, item: str, status: str, error: str | None = None) -> None:
    await pool.execute(
        "UPDATE source_items SET status = $2, error = $3 WHERE platform_item_id = $1",
        item,
        status,
        error,
    )


async def _read(client: httpx.AsyncClient, job_id: str) -> dict[str, Any]:
    response = await client.get(f"/api/jobs/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def test_submitted_link_is_listed_and_waits_for_discovery(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    job = await _submit(client)
    listed = (await client.get("/api/jobs")).json()

    assert (job["status"], job["platform"], job["url"]) == ("in_progress", "youtube", VIDEO)
    assert listed == [job]
    assert (await _read(client, job["id"]))["videos"] == []
    assert await pool.fetchval("SELECT submitted_by FROM acquisition_requests") == "gael"


async def test_video_follows_its_steps(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    job_id = (await _submit(client))["id"]
    await _discover(pool, 1)

    async def step() -> str | None:
        return (await _read(client, job_id))["videos"][0]["step"]

    assert await step() == "waiting"
    await pool.execute("UPDATE scraping_jobs SET status = 'processing' WHERE command = 'download'")
    assert await step() == "downloading"
    await pool.execute("UPDATE scraping_jobs SET status = 'done'")
    await _set(pool, "v0", "queued_transcription")
    assert await step() == "audio_ready"
    await _set(pool, "v0", "transcribing")
    assert await step() == "transcribing"
    await _set(pool, "v0", "transcribed")

    job = await _read(client, job_id)
    assert job["status"] == "succeeded"
    assert job["title"] == "T0"
    assert job["videos"][0] | {"id": None} == {
        "id": None,
        "url": "https://youtu.be/v0",
        "title": "T0",
        "duration_s": None,
        "status": "succeeded",
        "step": None,
        "error": None,
        "transcribed_by": None,
        "is_next": False,
    }


async def test_announced_next_video_is_the_one_downloaded(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client))["id"]
    await _discover(pool, 6)
    await pool.execute("UPDATE sources SET rate_limit_jobs = NULL, rate_limit_period_s = NULL")
    # Mises en file ensemble, comme les vidéos d'une chaîne.
    await pool.execute("UPDATE scraping_jobs SET created_at = now()")

    for _ in range(6):
        videos = (await _read(client, job_id))["videos"]
        [announced] = [video["id"] for video in videos if video["is_next"]]
        taken = await claim_next_pending_job("test", pool=pool)
        assert taken is not None
        assert str(taken["source_item_id"]) == announced
    assert not any(v["is_next"] for v in (await _read(client, job_id))["videos"])


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        (["transcribed", "transcribed"], "succeeded"),
        (["transcribed", "failed"], "completed_with_failures"),
        (["failed", "failed"], "completed_with_failures"),
        (["failed", "queued_transcription"], "in_progress"),
    ],
)
async def test_channel_status_sums_up_its_videos(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    statuses: list[str],
    expected: str,
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 2)
    for n, status in enumerate(statuses):
        await _set(pool, f"v{n}", status)

    job = await _read(client, job_id)

    assert job["status"] == expected
    assert job["title"] is None
    assert job["counts"] == {
        "total": 2,
        "audio_ready": statuses.count("queued_transcription"),
        "succeeded": statuses.count("transcribed"),
        "failed": statuses.count("failed"),
    }


async def test_failed_single_video_fails_the_job_with_its_reason(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    job_id = (await _submit(client))["id"]
    await _discover(pool, 1)
    await _set(pool, "v0", "failed", "vidéo privée")

    job = await _read(client, job_id)

    assert (job["status"], job["error"]) == ("failed", "vidéo privée")
    assert job["videos"][0]["error"] == "vidéo privée"


async def test_failed_discovery_gives_its_reason(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    discover = await claim_next_pending_job("test", pool=pool)
    assert discover is not None
    await mark_job_failed(discover["id"], "chaîne inexistante", pool=pool)
    await pool.execute("UPDATE acquisition_requests SET status = 'failed'")

    job = await _read(client, job_id)

    assert (job["status"], job["error"]) == ("failed", "chaîne inexistante")


async def test_cancelled_job_does_not_leave_videos_in_progress(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    job_id = (await _submit(client))["id"]
    await _discover(pool, 1)
    await pool.execute("UPDATE acquisition_requests SET status = 'cancelled'")

    job = await _read(client, job_id)

    assert (job["status"], job["error"]) == ("failed", "CANCELLED")
    assert (job["videos"][0]["status"], job["videos"][0]["error"]) == ("failed", "CANCELLED")


async def test_jobs_and_results_of_someone_else_are_unknown(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    job_id = (await _submit(client))["id"]
    await _discover(pool, 1)
    video_id = (await _read(client, job_id))["videos"][0]["id"]
    assert (await client.get(f"/api/results/{video_id}")).status_code == 200

    await pool.execute("UPDATE acquisition_requests SET user_id = $1", uuid4())

    assert (await client.get("/api/jobs")).json() == []
    assert (await client.get(f"/api/jobs/{job_id}")).status_code == 404
    assert (await client.get(f"/api/results/{video_id}")).status_code == 404


async def test_only_the_account_of_the_submitter_is_used(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    await insert_active_credential(pool, platform="youtube")
    await _submit(client)
    assert await pool.fetchval("SELECT credentials_id FROM sources") is None

    owner: UUID = await pool.fetchval("SELECT user_id FROM api_keys")
    mine = await insert_active_credential(pool, platform="youtube", user_id=owner)
    await insert_active_credential(pool, platform="youtube")
    await _submit(client, CHANNEL)
    used = await pool.fetchval("SELECT credentials_id FROM sources WHERE url = $1", CHANNEL)
    assert used == mine


async def test_address_without_scheme_is_completed(client: httpx.AsyncClient) -> None:
    job = await _submit(client, " youtube.com/@chaine ")
    assert job["url"] == "https://youtube.com/@chaine"


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"url": "https://example.org/v"}, 400),
        ({"url": "https://youtube.com.example.org/v"}, 400),
        ({"url": "javascript://youtube.com/%0aalert(1)"}, 422),
        ({"url": "file://youtube.com/etc/passwd"}, 422),
        ({"url": "https://[bad"}, 400),
        ({"url": "https://youtube.com/\x00a"}, 422),
        ({"url": ""}, 422),
        ({"url": VIDEO, "webhook": "https://x"}, 422),
    ],
)
async def test_refused_address_creates_nothing(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    body: dict[str, str],
    status: int,
) -> None:
    response = await client.post("/api/jobs", json=body)

    assert response.status_code == status
    assert await pool.fetchval("SELECT count(*) FROM sources") == 0


async def test_unknown_job_and_limit(client: httpx.AsyncClient) -> None:
    await _submit(client)
    newest = await _submit(client, CHANNEL)

    assert [j["id"] for j in (await client.get("/api/jobs?limit=1")).json()] == [newest["id"]]
    assert (await client.get("/api/jobs?limit=0")).status_code == 422
    assert (await client.get(f"/api/jobs/{uuid4()}")).status_code == 404
    assert (await client.get("/api/jobs/pas-un-uuid")).status_code == 422


async def test_downloads_wait_while_too_many_audios_are_waiting(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    await _submit(client, CHANNEL)
    await pool.execute("UPDATE sources SET rate_limit_jobs = NULL, rate_limit_period_s = NULL")
    await _discover(pool, MAX_WAITING_AUDIOS + 2)
    for n in range(MAX_WAITING_AUDIOS):
        job = await claim_next_pending_job("test", pool=pool)
        assert job is not None and job["command"] == "download"
        audio = f"/mnt/corpus-audio/v{n}.mp3"
        event = {"type": "item_done", "item_id": f"v{n}", "audio_path": audio}
        await handle_scraper_event(event, job, pool=pool)

    assert await claim_next_pending_job("test", pool=pool) is None

    # Une autre demande est tout de même énumérée, et la suite repart d'elle-même.
    await _submit(client, VIDEO)
    await _discover(pool, 0)
    await pool.execute(
        "UPDATE transcription_jobs SET status = 'done' "
        "WHERE id = (SELECT id FROM transcription_jobs LIMIT 1)"
    )
    job = await claim_next_pending_job("test", pool=pool)
    assert job is not None and job["command"] == "download"


async def test_retry_searches_again_a_refused_link_with_the_account_added_since(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    refused = await claim_next_pending_job("test", pool=pool)
    assert refused is not None
    await mark_job_failed(refused["id"], "connexion requise", pool=pool)
    await pool.execute("UPDATE acquisition_requests SET status = 'failed'")
    owner = await pool.fetchval("SELECT user_id FROM acquisition_requests")
    account = await insert_active_credential(pool, platform="youtube", user_id=owner)

    response = await client.post(f"/api/jobs/{job_id}/retry")

    assert response.status_code == 202, response.text
    assert (response.json()["status"], response.json()["error"]) == ("in_progress", None)
    again = await claim_next_pending_job("test", pool=pool)
    assert again is not None
    assert (again["command"], again["credentials_id"]) == ("discover", account)
    # Un double clic ne lance pas deux recherches.
    assert (await client.post(f"/api/jobs/{job_id}/retry")).status_code == 409


async def test_retry_downloads_only_the_failed_videos(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 3)
    await pool.execute("UPDATE scraping_jobs SET status = 'done'")
    await _set(pool, "v0", "transcribed")
    await _set(pool, "v1", "failed", "vidéo privée")
    await _set(pool, "v2", "failed", "coupure")

    job = (await client.post(f"/api/jobs/{job_id}/retry")).json()

    assert job["status"] == "in_progress"
    assert job["counts"] == {"total": 3, "audio_ready": 0, "succeeded": 1, "failed": 0}
    queued = await pool.fetch(
        "SELECT i.platform_item_id FROM scraping_jobs j "
        "JOIN source_items i ON i.id = j.source_item_id WHERE j.status = 'pending'"
    )
    assert sorted(row[0] for row in queued) == ["v1", "v2"]
    assert (await client.post(f"/api/jobs/{job_id}/retry")).status_code == 409


async def test_retry_refuses_what_has_not_failed(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    job_id = (await _submit(client))["id"]
    await _discover(pool, 1)

    running = await client.post(f"/api/jobs/{job_id}/retry")
    await _set(pool, "v0", "failed")
    await pool.execute("UPDATE acquisition_requests SET status = 'cancelled'")
    cancelled = await client.post(f"/api/jobs/{job_id}/retry")

    for response in (running, cancelled):
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "NOTHING_TO_RETRY"


async def test_retry_ignores_the_job_of_someone_else(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
) -> None:
    job_id = (await _submit(client))["id"]
    await pool.execute(
        "UPDATE acquisition_requests SET status = 'failed', user_id = $1", uuid4()
    )

    assert (await client.post(f"/api/jobs/{job_id}/retry")).status_code == 404
    assert await pool.fetchval("SELECT status FROM acquisition_requests") == "failed"


async def test_transcribed_video_names_the_service_that_did_it(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 2)
    # Une première tentative, par un autre service, n'a rien donné.
    attempts = [("failed", "deepgram", 3), ("done", "assemblyai", 2), ("done", "openai-whisper", 1)]
    for status, provider, day in attempts:
        await pool.execute(
            "INSERT INTO transcription_jobs (source_item_id, tenant_id, audio_path, "
            "worker_pool_id, status, provider_used, completed_at) "
            "SELECT id, tenant_id, 'x', 'shared_default', $1, $2, make_date(2031, 1, $3) "
            "FROM source_items WHERE platform_item_id = 'v0'",
            status,
            provider,
            day,
        )
    await _set(pool, "v0", "transcribed")

    videos = {v["title"]: v for v in (await _read(client, job_id))["videos"]}

    assert len(videos) == 2
    assert videos["T0"]["transcribed_by"] == "assemblyai"
    assert videos["T1"]["transcribed_by"] is None
