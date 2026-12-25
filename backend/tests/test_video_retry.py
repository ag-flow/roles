"""Relance d'une seule vidéo en échec."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from uuid import UUID, uuid4

import asyncpg
import httpx

from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_account_pace import _account, _channel
from tests.test_job_pace import _claim
from tests.test_jobs import _discover, _read, _submit, client  # noqa: F401


async def _retry(client: httpx.AsyncClient, job_id: str, video_id: str) -> httpx.Response:
    return await client.post(f"/api/jobs/{job_id}/videos/{video_id}/retry")


async def _failed_channel(
    client: httpx.AsyncClient, pool: asyncpg.Pool, name: str, count: int = 3
) -> tuple[str, list[str]]:
    """Une chaîne finie, toutes ses vidéos en échec : son id et ceux de ses vidéos."""
    await _channel(client, name)
    await _discover(pool, count)
    row = await pool.fetchrow(
        "SELECT id, source_id FROM acquisition_requests ORDER BY created_at DESC LIMIT 1"
    )
    assert row is not None
    await pool.execute("UPDATE scraping_jobs SET status = 'failed' WHERE source_id = $1", row[1])
    await pool.execute(
        "UPDATE source_items SET status = 'failed', error = 'coupure' WHERE source_id = $1", row[1]
    )
    videos = (await _read(client, str(row[0])))["videos"]
    return str(row[0]), [video["id"] for video in videos]


async def test_only_the_chosen_video_is_retried(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id, videos = await _failed_channel(client, pool, "un")

    response = await _retry(client, job_id, videos[1])

    assert response.status_code == 202
    assert response.json()["counts"]["failed"] == 2
    shown = {video["id"]: video for video in (await _read(client, job_id))["videos"]}
    assert shown[videos[1]]["step"] == "waiting"
    assert shown[videos[1]]["error"] is None
    assert [shown[key]["status"] for key in (videos[0], videos[2])] == ["failed", "failed"]
    # Un double clic ne la télécharge pas deux fois.
    again = await _retry(client, job_id, videos[1])
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "NOTHING_TO_RETRY")
    claimed = await _claim(pool)
    assert claimed is not None and claimed["source_item_id"] == UUID(videos[1])
    assert await _claim(pool) is None


async def test_retried_video_goes_before_the_rest_of_every_channel(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _account(pool, None, None)
    await _channel(client, "ancienne")
    await _discover(pool, 3)
    job_id, videos = await _failed_channel(client, pool, "recente")

    assert (await _retry(client, job_id, videos[2])).status_code == 202

    job = await _read(client, job_id)
    assert job["waiting_for_previous"] is False
    assert [video["id"] for video in job["videos"] if video["is_next"]] == [videos[2]]
    claimed = await _claim(pool)
    assert claimed is not None and claimed["source_item_id"] == UUID(videos[2])

    # Elle seule double : la suite de sa chaîne attend toujours son tour.
    assert (await client.post(f"/api/jobs/{job_id}/retry")).status_code == 202
    assert (await _read(client, job_id))["waiting_for_previous"] is True


async def test_video_that_cannot_be_retried_is_refused(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id, videos = await _failed_channel(client, pool, "un")
    other_id, others = await _failed_channel(client, pool, "deux")
    await pool.execute(
        "UPDATE acquisition_requests SET status = 'cancelled' WHERE id = $1", UUID(other_id)
    )
    await pool.execute(
        "UPDATE source_items SET status = 'transcribed' WHERE id = $1", UUID(videos[0])
    )

    refused = [
        await _retry(client, job_id, videos[0]),  # déjà transcrite
        await _retry(client, job_id, others[0]),  # vidéo d'un autre travail
        await _retry(client, job_id, str(uuid4())),
        await _retry(client, other_id, others[0]),  # travail en pause
    ]
    assert [response.status_code for response in refused] == [409] * 4

    # La recherche a échoué : relancer une vidéo ne doit pas la recommencer.
    await pool.execute(
        "UPDATE acquisition_requests SET status = 'failed' WHERE id = $1", UUID(job_id)
    )
    assert (await _retry(client, job_id, videos[1])).status_code == 409
    assert await _claim(pool) is None


async def test_video_of_someone_else_is_out_of_reach(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id, videos = await _failed_channel(client, pool, "un")
    await pool.execute("UPDATE acquisition_requests SET user_id = $1", uuid4())

    assert (await _retry(client, job_id, videos[0])).status_code == 404
    assert await _claim(pool) is None


async def test_retried_videos_do_not_overtake_what_others_submitted_before(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id, videos = await _failed_channel(client, pool, "un")
    await _submit(client, "https://www.tiktok.com/@zoe/video/1")
    await _discover(pool, 1)
    single = await pool.fetchval(
        "SELECT source_item_id FROM scraping_jobs WHERE command = 'download' AND status = 'pending'"
    )
    await _submit(client, "https://www.tiktok.com/@lea/video/2")
    await pool.execute("UPDATE acquisition_requests SET user_id = $1 WHERE id <> $2",
                       uuid4(), UUID(job_id))  # fmt: skip

    for video in videos[:2]:
        assert (await _retry(client, job_id, video)).status_code == 202

    taken = [await _claim(pool) for _ in range(4)]
    assert [job and (job["command"], job["source_item_id"]) for job in taken] == [
        ("discover", None),
        ("download", single),
        ("download", UUID(videos[0])),
        ("download", UUID(videos[1])),
    ]


async def test_retried_video_held_by_its_pace_does_not_hold_the_next_channels(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id, videos = await _failed_channel(client, pool, "ancienne")
    await _channel(client, "recente")
    await _discover(pool, 2)
    pace = {"rate_limit_jobs": 1, "rate_limit_period_s": 86400}
    assert (await client.patch(f"/api/jobs/{job_id}", json=pace)).status_code == 200
    await pool.execute(
        "UPDATE scraping_jobs SET claimed_at = now() WHERE source_item_id = $1", UUID(videos[1])
    )

    assert (await _retry(client, job_id, videos[0])).status_code == 202

    claimed = await _claim(pool)
    assert claimed is not None and claimed["source_item_id"] != UUID(videos[0])
