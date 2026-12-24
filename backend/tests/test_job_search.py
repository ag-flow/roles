"""Recherche des vidéos d'une chaîne : liste visible avant la fin, et recherche échouée."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from typing import Any

import asyncpg
import httpx

from role_builder.db_helpers.scraping_jobs import claim_next_pending_job
from role_builder.services import scraper_orchestrator
from role_builder.services.event_handlers import handle_scraper_event
from role_builder.services.scraper_orchestrator import ScraperOrchestrator
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_jobs import CHANNEL, _read, _submit, client  # noqa: F401


def _items(*names: str) -> list[dict[str, Any]]:
    return [{"id": n, "url": f"https://youtu.be/{n}", "title": n.upper()} for n in names]


async def test_videos_are_visible_before_the_end_of_the_search(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    search = await claim_next_pending_job("test", pool=pool)
    assert search is not None

    await handle_scraper_event({"type": "found", "items": _items("a")}, search, pool=pool)

    job = await _read(client, job_id)
    assert (job["status"], job["searching"], job["counts"]["total"]) == ("in_progress", True, 1)
    # Première vidéo d'une chaîne, elle ne lui donne pas son titre.
    assert job["title"] is None
    assert [v["step"] for v in job["videos"]] == ["waiting"]
    # La chaîne n'est pas encore connue en entier : rien ne se télécharge.
    assert await claim_next_pending_job("test", pool=pool) is None

    end = {"type": "discovered", "total": 2, "items": _items("a", "b")}
    await handle_scraper_event(end, search, pool=pool)

    job = await _read(client, job_id)
    assert (job["searching"], job["counts"]["total"]) == (False, 2)
    assert await claim_next_pending_job("test", pool=pool) is not None


async def test_interrupted_search_does_not_leave_its_videos_waiting(
    client: httpx.AsyncClient, pool: asyncpg.Pool, monkeypatch: Any
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]

    async def run_task(_payload: dict[str, Any]) -> Any:
        yield {"type": "found", "items": _items("a")}
        yield {"type": "error", "error": "Instagram refuse"}
        yield {"type": "_exit", "returncode": 2}

    monkeypatch.setattr(scraper_orchestrator, "run_task", run_task)
    search = await claim_next_pending_job("test", pool=pool)
    assert search is not None
    await ScraperOrchestrator(pool=pool).process_one_job(search)

    job = await _read(client, job_id)
    video = job["videos"][0]
    assert (job["status"], job["error"], job["searching"]) == ("failed", "Instagram refuse", False)
    assert job["title"] is None
    assert (video["status"], video["error"]) == ("failed", "SEARCH_FAILED")
    alone = (await client.get(f"/api/results/{video['id']}")).json()
    assert (alone["status"], alone["error"]) == ("failed", "SEARCH_FAILED")

    assert (await client.post(f"/api/jobs/{job_id}/retry")).status_code == 202
    job = await _read(client, job_id)
    assert (job["searching"], job["videos"][0]["status"]) == (True, "in_progress")


async def test_channel_stopped_during_its_search_does_not_change_any_more(
    client: httpx.AsyncClient, pool: asyncpg.Pool, monkeypatch: Any
) -> None:
    job_id = (await _submit(client, CHANNEL))["id"]
    closed = False

    async def run_task(_payload: dict[str, Any]) -> Any:
        nonlocal closed
        try:
            yield {"type": "found", "items": _items("a")}
            assert (await client.post(f"/api/jobs/{job_id}/cancel")).status_code == 200
            yield {"type": "found", "items": _items("b")}
            yield {"type": "discovered", "total": 3, "items": _items("a", "b", "c")}
        finally:
            closed = True

    monkeypatch.setattr(scraper_orchestrator, "run_task", run_task)
    search = await claim_next_pending_job("test", pool=pool)
    assert search is not None
    await ScraperOrchestrator(pool=pool).process_one_job(search)

    job = await _read(client, job_id)
    assert (job["error"], job["counts"]["total"]) == ("CANCELLED", 1)
    # Seule trouvée, la vidéo ne donne pas pour autant son titre à la chaîne.
    assert job["title"] is None
    # Quitter le flux est ce qui arrête la recherche chez le téléchargeur.
    assert closed
    assert await pool.fetchval("SELECT status FROM scraping_jobs") == "cancelled"
