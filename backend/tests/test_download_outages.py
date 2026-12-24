"""Coupures du téléchargeur et disque plein : les vidéos attendent au lieu d'échouer."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest

from role_builder.config import settings
from role_builder.db_helpers.scraping_jobs import claim_next_pending_job, requeue_stale_jobs
from role_builder.services import scraper_orchestrator
from role_builder.services.downloader_client import (
    DownloaderUnreachableError,
    DownloadInterruptedError,
)
from role_builder.services.scraper_orchestrator import ScraperOrchestrator
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_jobs import CHANNEL, _discover, _read, _submit, client  # noqa: F401

Broken = Callable[[Exception], None]


@pytest.fixture
def broken(monkeypatch: pytest.MonkeyPatch) -> Broken:
    def install(error: Exception) -> None:
        async def run_task(_payload: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
            raise error
            yield {}

        monkeypatch.setattr(scraper_orchestrator, "run_task", run_task)

    return install


async def _attempt(pool: asyncpg.Pool) -> None:
    job = await claim_next_pending_job("test", pool=pool)
    assert job is not None
    await ScraperOrchestrator(pool=pool).process_one_job(job)


async def test_video_waits_as_long_as_the_downloader_is_unreachable(
    client: httpx.AsyncClient, pool: asyncpg.Pool, broken: Broken
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    await _discover(pool, 2)
    broken(DownloaderUnreachableError("téléchargeur injoignable"))

    # Rien n'a commencé : ni le nombre d'essais, ni le rythme de la chaîne ne comptent.
    for _ in range(5):
        await _attempt(pool)

    assert [v["step"] for v in (await _read(client, job_id))["videos"]] == ["waiting", "waiting"]


async def test_search_waits_as_long_as_the_downloader_is_unreachable(
    client: httpx.AsyncClient, pool: asyncpg.Pool, broken: Broken
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    broken(DownloaderUnreachableError("téléchargeur injoignable"))

    await _attempt(pool)

    assert (await _read(client, job_id))["status"] == "in_progress"
    assert (await claim_next_pending_job("test", pool=pool) or {})["command"] == "discover"


async def test_video_that_keeps_interrupting_the_downloader_ends_up_failed(
    client: httpx.AsyncClient, pool: asyncpg.Pool, broken: Broken
) -> None:
    """Une vidéo qui fait tomber le service le ferait tomber sans fin."""
    job_id = (await _submit(client))["id"]
    await _discover(pool, 1)
    broken(DownloadInterruptedError("téléchargement interrompu"))

    await _attempt(pool)
    await _attempt(pool)
    assert (await _read(client, job_id))["status"] == "in_progress"
    await _attempt(pool)

    job = await _read(client, job_id)
    assert (job["status"], job["error"]) == ("failed", "téléchargement interrompu")


async def test_restarts_of_the_backend_do_not_count_as_interruptions(
    client: httpx.AsyncClient, pool: asyncpg.Pool, broken: Broken
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    for _ in range(3):
        await claim_next_pending_job("test", pool=pool)
        await requeue_stale_jobs(pool=pool)
    broken(DownloadInterruptedError("téléchargement interrompu"))

    await _attempt(pool)

    assert (await _read(client, job_id))["status"] == "in_progress"


@pytest.mark.parametrize("restarted", [False, True])
async def test_cancelled_job_does_not_come_back_after_an_outage(
    client: httpx.AsyncClient, pool: asyncpg.Pool, broken: Broken, restarted: bool
) -> None:
    job_id = (await _submit(client))["id"]
    await _discover(pool, 1)
    job = await claim_next_pending_job("test", pool=pool)
    assert job is not None
    await pool.execute("UPDATE scraping_jobs SET status = 'processing' WHERE id = $1", job["id"])
    assert (await client.post(f"/api/jobs/{job_id}/cancel")).status_code == 200

    if restarted:
        await requeue_stale_jobs(pool=pool)
    else:
        broken(DownloadInterruptedError("téléchargement interrompu"))
        await ScraperOrchestrator(pool=pool).process_one_job(job)

    assert await claim_next_pending_job("test", pool=pool) is None


@pytest.mark.parametrize("cause", ["disque plein", "volume absent"])
async def test_nothing_starts_without_a_usable_disk_and_all_resumes_after(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    cause: str,
) -> None:
    await _submit(client, CHANNEL)
    started = asyncio.Event()

    async def run_task(_payload: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
        started.set()
        yield {"type": "_exit", "returncode": 0}

    monkeypatch.setattr(scraper_orchestrator, "run_task", run_task)
    monkeypatch.setattr(scraper_orchestrator, "OUTAGE_PAUSE_S", 0.02)
    monkeypatch.setattr(settings, "audio_volume_dir", str(tmp_path))
    monkeypatch.setattr(settings, "audio_min_free_gb", 0)
    if cause == "disque plein":
        monkeypatch.setattr(settings, "audio_min_free_gb", 10**9)
    else:
        monkeypatch.setattr(settings, "audio_volume_dir", str(tmp_path / "absent"))
    stop = asyncio.Event()
    loop = asyncio.create_task(ScraperOrchestrator(pool=pool).run_loop(stop))

    await asyncio.sleep(0.3)
    assert not started.is_set()
    assert await pool.fetchval("SELECT status FROM scraping_jobs") == "pending"

    monkeypatch.setattr(settings, "audio_volume_dir", str(tmp_path))
    monkeypatch.setattr(settings, "audio_min_free_gb", 0)
    await asyncio.wait_for(started.wait(), timeout=5)
    stop.set()
    await loop


async def test_queue_pauses_after_an_outage(
    client: httpx.AsyncClient, pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Sans pause, une coupure userait en un instant les essais de chaque vidéo."""
    await _submit(client, CHANNEL)
    attempts = 0

    async def run_task(_payload: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
        nonlocal attempts
        attempts += 1
        raise DownloadInterruptedError("téléchargement interrompu")
        yield {}

    monkeypatch.setattr(scraper_orchestrator, "run_task", run_task)
    monkeypatch.setattr(settings, "audio_volume_dir", str(tmp_path))
    monkeypatch.setattr(settings, "audio_min_free_gb", 0)
    monkeypatch.setattr(settings, "max_concurrent_scrapers", 1)
    stop = asyncio.Event()
    loop = asyncio.create_task(ScraperOrchestrator(pool=pool).run_loop(stop))

    # Plus long que l'attente ordinaire entre deux lectures de la file (2 s).
    await asyncio.sleep(2.5)
    stop.set()
    await loop

    assert attempts == 1
