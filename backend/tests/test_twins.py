"""Doublons entre réseaux : une seule des vidéos jumelles est téléchargée."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest

from role_builder.config import settings
from role_builder.db_helpers.scraping_jobs import mark_job_failed, mark_job_processing
from role_builder.services import jobs, scraper_orchestrator
from role_builder.services.event_handlers import handle_scraper_event
from role_builder.services.twins import settle_twins
from tests.mcp_server.test_mcp_server import _call, _session
from tests.results_helpers import insert_result
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_job_pace import _claim
from tests.test_jobs import _read, _submit, client  # noqa: F401

NOW = datetime(2026, 12, 20, 17, tzinfo=UTC)
LINKS = {
    "instagram": "https://www.instagram.com/clea_ux/reels/",
    "tiktok": "https://www.tiktok.com/@clea_ux",
}


async def _channel(
    client: httpx.AsyncClient, pool: asyncpg.Pool, platform: str, days: list[int]
) -> str:
    """Une chaîne sans limite de rythme, une vidéo par jour demandé ; rend son id."""
    job_id = (await _submit(client, LINKS[platform]))["id"]
    pace = {"rate_limit_jobs": None, "rate_limit_period_s": None}
    await client.patch(f"/api/jobs/{job_id}", json=pace)
    # Une recherche est réservée à l'orchestrateur : prise ici sans passer par la file.
    job = await pool.fetchrow(
        "UPDATE scraping_jobs SET status = 'done' WHERE command = 'discover' "
        "AND status = 'pending' RETURNING *"
    )
    shift = timedelta(seconds=70 if platform == "tiktok" else 0)
    items = [
        {
            "id": f"{platform}{day}",
            "url": f"https://www.{platform}.com/v/{day}",
            "title": f"Astuce numéro {day} pour ton interface",
            "published_at": (NOW - timedelta(days=day) - shift).isoformat(),
        }
        for day in days
    ]
    await handle_scraper_event({"type": "discovered", "items": items}, dict(job), pool=pool)
    return job_id


async def _next(pool: asyncpg.Pool) -> str | None:
    """Ce que fait la boucle de l'orchestrateur : régler les doublons, puis prendre."""
    await settle_twins(pool=pool)
    job = await _claim(pool)
    if job is None:
        return None
    await mark_job_processing(job["id"], pool=pool)
    return await pool.fetchval(
        "SELECT platform_item_id FROM source_items WHERE id = $1", job["source_item_id"]
    )


async def _finish(pool: asyncpg.Pool, name: str, error: str | None = None) -> None:
    item_id = await pool.fetchval(
        "UPDATE source_items SET status = $2, error = $3 WHERE platform_item_id = $1 RETURNING id",
        name,
        "failed" if error else "transcribed",
        error,
    )
    job_id = await pool.fetchval(
        "SELECT id FROM scraping_jobs WHERE source_item_id = $1 AND status = 'processing'", item_id
    )
    if error:
        await mark_job_failed(job_id, error, pool=pool)
        return
    await pool.execute("UPDATE scraping_jobs SET status = 'done' WHERE id = $1", job_id)
    await insert_result(pool, item_id, created_at=datetime.now(UTC))


async def _statuses(client: httpx.AsyncClient, job_id: str) -> dict[str, str]:
    videos = (await _read(client, job_id))["videos"]
    return {video["url"].rsplit("/", 1)[1]: video["status"] for video in videos}


async def _video(client: httpx.AsyncClient, job_id: str, day: int) -> dict[str, Any]:
    videos = (await _read(client, job_id))["videos"]
    return next(video for video in videos if video["url"].endswith(f"/{day}"))


async def test_two_networks_share_the_downloads(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    insta = await _channel(client, pool, "instagram", [1, 2, 3, 4])
    tiktok = await _channel(client, pool, "tiktok", [1, 2, 3, 4, 5])
    # Un seul téléchargement à la fois par réseau : ils avancent en parallèle.
    await pool.execute("UPDATE sources SET rate_limit_jobs = 1, rate_limit_period_s = 3600")

    taken = []
    for _ in range(3):
        taken += [await _next(pool), await _next(pool)]
        await pool.execute("UPDATE scraping_jobs SET claimed_at = claimed_at - interval '2 hours'")

    assert [name and name[-1] for name in taken] == ["1", "2", "3", "4", "5", None]
    assert {name[:-1] for name in taken[:2] if name} == {"instagram", "tiktok"}
    shown = [await _statuses(client, insta), await _statuses(client, tiktok)]
    for day in "1234":
        assert sorted(s[day] for s in shown) == ["duplicate", "in_progress"]


async def test_twin_of_a_transcribed_video_is_a_duplicate(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    insta = await _channel(client, pool, "instagram", [1])
    assert await _next(pool) == "instagram1"
    await _finish(pool, "instagram1")
    tiktok = await _channel(client, pool, "tiktok", [1])

    assert await _next(pool) is None

    job = await _read(client, tiktok)
    assert job["status"] == "succeeded"
    assert job["counts"] == {
        "total": 1, "audio_ready": 0, "succeeded": 0, "failed": 0, "duplicates": 1,
    }  # fmt: skip
    original = await _video(client, insta, 1)
    assert job["videos"][0]["original"] == {
        "id": original["id"],
        "platform": "instagram",
        "url": "https://www.instagram.com/v/1",
        "transcribed": True,
    }
    read = (await client.get(f"/api/results/{job['videos'][0]['id']}")).json()
    assert (read["status"], read["duplicate_of"]) == ("duplicate", original["id"])


async def test_failed_video_becomes_the_duplicate_and_its_twin_is_downloaded(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    insta = await _channel(client, pool, "instagram", [1])
    tiktok = await _channel(client, pool, "tiktok", [1])
    first = await _next(pool)
    assert first is not None
    assert await _next(pool) is None
    await _finish(pool, first, "coupure")

    second = await _next(pool)

    assert {first, second} == {"instagram1", "tiktok1"}
    job_of = {"instagram1": insta, "tiktok1": tiktok}
    assert await _statuses(client, job_of[first]) == {"1": "duplicate"}

    # Les deux ont échoué : on ne tourne pas en rond, et aucune ne cache l'échec de l'autre.
    await _finish(pool, second, "coupure")
    assert await _next(pool) is None
    for job_id in job_of.values():
        assert await _statuses(client, job_id) == {"1": "failed"}

    assert (await client.post(f"/api/jobs/{job_of[first]}/retry")).status_code == 202
    assert await _next(pool) == first
    assert await _next(pool) is None
    assert await _statuses(client, job_of[second]) == {"1": "duplicate"}


async def test_failed_video_gives_way_to_a_twin_still_waiting(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    insta = await _channel(client, pool, "instagram", [1])
    await _next(pool)
    await _finish(pool, "instagram1", "coupure")
    await _channel(client, pool, "tiktok", [1])

    assert await _next(pool) == "tiktok1"
    assert await _statuses(client, insta) == {"1": "duplicate"}


async def test_paused_job_does_not_keep_its_twins_waiting(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    insta = await _channel(client, pool, "instagram", [1])
    tiktok = await _channel(client, pool, "tiktok", [1])
    assert (await client.post(f"/api/jobs/{insta}/cancel")).status_code == 200

    assert await _next(pool) == "tiktok1"
    await _finish(pool, "tiktok1")

    # La vidéo déjà obtenue ailleurs n'est pas retéléchargée : il n'y a plus rien à reprendre.
    assert await _next(pool) is None
    assert (await client.post(f"/api/jobs/{insta}/resume")).status_code == 409
    assert (await _read(client, insta))["status"] == "succeeded"
    assert await _statuses(client, tiktok) == {"1": "succeeded"}


async def test_duplicate_can_be_transcribed_anyway(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _channel(client, pool, "instagram", [1])
    await _next(pool)
    await _finish(pool, "instagram1")
    tiktok = await _channel(client, pool, "tiktok", [1])
    await settle_twins(pool=pool)
    video = await _video(client, tiktok, 1)
    assert video["status"] == "duplicate"

    response = await client.post(f"/api/jobs/{tiktok}/videos/{video['id']}/retry")

    assert response.status_code == 202
    assert await _next(pool) == "tiktok1"


@pytest.mark.parametrize(("transcribed", "expected"), [(False, "tiktok1"), (True, None)])
async def test_purging_an_original_without_text_frees_its_duplicate(
    client: httpx.AsyncClient, pool: asyncpg.Pool, transcribed: bool, expected: str | None
) -> None:
    insta = await _channel(client, pool, "instagram", [1])
    await _next(pool)
    tiktok = await _channel(client, pool, "tiktok", [1])
    await settle_twins(pool=pool)
    assert await _statuses(client, tiktok) == {"1": "duplicate"}
    if transcribed:
        await _finish(pool, "instagram1")
    else:
        # Arrêtée avant d'aboutir.
        await pool.execute("UPDATE scraping_jobs SET status = 'cancelled' WHERE status <> 'done'")
        await pool.execute("UPDATE acquisition_requests SET status = 'cancelled' WHERE id = $1",
                           UUID(insta))  # fmt: skip

    owner = await pool.fetchval("SELECT user_id FROM acquisition_requests LIMIT 1")
    # Par le service : une clé d'API n'a pas le droit de purger.
    await jobs.purge_job(UUID(insta), user_id=owner, running=[], pool=pool)

    assert await _next(pool) == expected
    if transcribed:
        video = await _video(client, tiktok, 1)
        assert (video["status"], video["original"]) == ("duplicate", None)


async def test_videos_of_someone_else_are_never_twins(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _channel(client, pool, "instagram", [1])
    await _next(pool)
    await _finish(pool, "instagram1")
    await pool.execute("UPDATE acquisition_requests SET user_id = $1", uuid4())
    await _channel(client, pool, "tiktok", [1])

    assert await _next(pool) == "tiktok1"


async def test_expired_text_does_not_make_a_duplicate(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _channel(client, pool, "instagram", [1])
    await _next(pool)
    await _finish(pool, "instagram1")
    await pool.execute("DELETE FROM transcription_results")
    await _channel(client, pool, "tiktok", [1])

    assert await _next(pool) == "tiktok1"


async def test_job_is_not_over_before_its_original_has_a_text(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _channel(client, pool, "instagram", [1])
    await _next(pool)
    tiktok = await _channel(client, pool, "tiktok", [1])
    await settle_twins(pool=pool)
    assert await _statuses(client, tiktok) == {"1": "duplicate"}
    assert (await _read(client, tiktok))["status"] == "in_progress"

    await _finish(pool, "instagram1")
    assert (await _read(client, tiktok))["status"] == "succeeded"


async def test_paused_job_never_restarts_by_itself(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _channel(client, pool, "instagram", [1])
    tiktok = await _channel(client, pool, "tiktok", [1])
    assert await _next(pool) == "instagram1"
    await client.post(f"/api/jobs/{tiktok}/cancel")
    await settle_twins(pool=pool)
    await _finish(pool, "instagram1", "coupure")

    assert await _next(pool) is None
    assert (await _read(client, tiktok))["error"] == "CANCELLED"

    assert (await client.post(f"/api/jobs/{tiktok}/resume")).status_code == 202
    assert await _next(pool) == "tiktok1"


async def test_exact_date_undoes_a_wrong_pair(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _channel(client, pool, "instagram", [1])
    await _next(pool)
    tiktok = await _channel(client, pool, "tiktok", [1])
    await settle_twins(pool=pool)
    await pool.execute(
        "UPDATE source_items SET exact_published_at = published_at - interval '7 days' "
        "WHERE platform_item_id = 'instagram1'"
    )
    await _finish(pool, "instagram1")

    assert await _next(pool) == "tiktok1"
    assert await _statuses(client, tiktok) == {"1": "in_progress"}


async def test_failure_written_after_the_swap_is_swapped_again(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    insta = await _channel(client, pool, "instagram", [1])
    await _next(pool)
    await _finish(pool, "instagram1", "coupure")
    await _channel(client, pool, "tiktok", [1])
    assert await _next(pool) == "tiktok1"
    await pool.execute(
        "UPDATE source_items SET status = 'failed' WHERE platform_item_id = 'instagram1'"
    )

    await settle_twins(pool=pool)

    assert await _statuses(client, insta) == {"1": "duplicate"}


async def test_duplicate_of_a_paused_job_can_be_undone(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _channel(client, pool, "instagram", [1])
    await _next(pool)
    await _finish(pool, "instagram1")
    tiktok = await _channel(client, pool, "tiktok", [1, 2])
    await settle_twins(pool=pool)
    await client.post(f"/api/jobs/{tiktok}/cancel")
    video = await _video(client, tiktok, 1)

    undone = await client.post(f"/api/jobs/{tiktok}/videos/{video['id']}/retry")

    assert undone.status_code == 202
    assert await _next(pool) is None
    await client.post(f"/api/jobs/{tiktok}/resume")
    assert await _next(pool) == "tiktok1"


async def test_resumed_job_keeps_its_duplicates(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _channel(client, pool, "instagram", [1])
    await _next(pool)
    await _finish(pool, "instagram1")
    tiktok = await _channel(client, pool, "tiktok", [1, 2])
    await settle_twins(pool=pool)
    await client.post(f"/api/jobs/{tiktok}/cancel")

    assert (await client.post(f"/api/jobs/{tiktok}/resume")).status_code == 202

    assert await _statuses(client, tiktok) == {"1": "duplicate", "2": "in_progress"}
    assert await _next(pool) == "tiktok2"


async def test_agent_is_sent_to_the_kept_video(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    insta = await _channel(client, pool, "instagram", [1])
    await _next(pool)
    await _finish(pool, "instagram1")
    tiktok = await _channel(client, pool, "tiktok", [1])
    await settle_twins(pool=pool)
    kept, key = (await _video(client, insta, 1))["id"], (await _video(client, tiktok, 1))["id"]

    async with _session(client) as session:
        page = await _call(session, "roles__list_videos", platform="tiktok")
        texts = await _call(session, "roles__get_results", keys=[key])
        one = await _call(session, "roles__get_result", id=key)

    assert page["counts"] == {"duplicate": 1}
    listed = page["creators"][0]["platforms"][0]["videos"][0]
    for shown in (listed, texts["videos"][0], one):
        assert (shown["status"], shown["duplicate_of"], shown["error"]) == ("duplicate", kept, None)


async def test_queue_downloads_only_one_of_the_twins(
    client: httpx.AsyncClient, pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """La vraie boucle de l'orchestrateur, sans `_next`."""
    await _channel(client, pool, "instagram", [1])
    await _channel(client, pool, "tiktok", [1])
    asked: list[Any] = []
    release = asyncio.Event()

    async def run_task(payload: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
        asked.append(payload)
        await release.wait()
        yield {"type": "_exit", "returncode": 0}

    monkeypatch.setattr(scraper_orchestrator, "run_task", run_task)
    monkeypatch.setattr(scraper_orchestrator, "_QUEUE_POLL_S", 0.02)
    monkeypatch.setattr(settings, "audio_volume_dir", str(tmp_path))
    monkeypatch.setattr(settings, "audio_min_free_gb", 0)
    monkeypatch.setattr(settings, "max_concurrent_scrapers", 3)
    stop = asyncio.Event()
    loop = asyncio.create_task(scraper_orchestrator.ScraperOrchestrator(pool=pool).run_loop(stop))

    await asyncio.sleep(0.5)
    stop.set()
    release.set()
    await loop

    assert len(asked) == 1
