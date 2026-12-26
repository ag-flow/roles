"""Fichier vidéo d'un site quelconque : du lien envoyé au texte, comme pour les autres réseaux."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from typing import Any

import asyncpg
import httpx

from role_builder.db_helpers.scraping_jobs import claim_next_pending_job, mark_job_failed
from role_builder.db_helpers.sources import get_source
from role_builder.services.download_request import build_request
from role_builder.services.event_handlers import handle_scraper_event
from tests.mcp_server.test_library_tools import LIST, _transcribed
from tests.mcp_server.test_mcp_server import _call, _session
from tests.services.acquisition.conftest import insert_active_credential, pool  # noqa: F401
from tests.test_jobs import _submit, client  # noqa: F401

LINK = "https://revoila.app/visual/revoila-presentation.mp4"
FOUND = {"id": "abc123", "url": LINK, "title": "revoila-presentation.mp4", "creator": None}


async def _search(pool: asyncpg.Pool) -> None:
    job = await claim_next_pending_job("test", pool=pool)
    assert job is not None and job["command"] == "discover"
    await handle_scraper_event({"type": "discovered", "items": [FOUND]}, job, pool=pool)
    await pool.execute("UPDATE scraping_jobs SET status = 'done' WHERE id = $1", job["id"])


async def _download(pool: asyncpg.Pool, event: dict[str, Any]) -> dict[str, Any]:
    job = await claim_next_pending_job("test", pool=pool)
    assert job is not None and job["command"] == "download"
    source = await get_source(job["source_id"], pool=pool)
    assert source is not None
    request = await build_request(job, source, pool=pool)
    await handle_scraper_event({"item_id": FOUND["id"], **event}, job, pool=pool)
    if event["type"] == "item_failed":
        await mark_job_failed(job["id"], error=event["error"], pool=pool)
    return request


async def _job(client: httpx.AsyncClient, job_id: str) -> dict[str, Any]:
    return (await client.get(f"/api/jobs/{job_id}")).json()


async def test_file_becomes_a_job_of_one_video(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    # Aucun compte d'un autre réseau ne doit partir vers un site quelconque.
    await insert_active_credential(pool, platform="youtube")
    submitted = await _submit(client, LINK)
    assert (submitted["platform"], submitted["url"]) == ("web", LINK)
    await _search(pool)

    request = await _download(
        pool,
        {
            "type": "item_done",
            "audio_path": "/audio/abc123.mp3",
            "metadata": {"size_bytes": 3, "format": "mp3"},
            "details": {"title": "Présentation de Revoilà", "duration_s": 58},
        },
    )

    assert (request["platform"], request["url"], request["item_id"]) == ("web", LINK, "abc123")
    assert "cookies_b64" not in request
    (video,) = (await _job(client, submitted["id"]))["videos"]
    assert (video["title"], video["duration_s"]) == ("Présentation de Revoilà", 58)
    assert (video["status"], video["step"]) == ("in_progress", "audio_ready")

    key = await _transcribed(pool, FOUND["id"])
    done = await _job(client, submitted["id"])
    assert (done["status"], done["counts"]["succeeded"]) == ("succeeded", 1)
    assert (await client.get(f"/api/results/{key}")).status_code == 200
    async with _session(client) as session:
        page = await _call(session, LIST, platform="web")
    (group,) = page["creators"]
    assert group["creator"] is None
    assert group["platforms"][0]["platform"] == "web"
    assert group["platforms"][0]["videos"][0]["key"] == key


async def test_untitled_file_keeps_its_name(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    submitted = await _submit(client, LINK)
    await _search(pool)

    await _download(
        pool,
        {
            "type": "item_done", "audio_path": "/a.mp3", "metadata": {},
            "details": {"title": None, "duration_s": None},
        },
    )  # fmt: skip

    (video,) = (await _job(client, submitted["id"]))["videos"]
    assert (video["title"], video["duration_s"]) == (FOUND["title"], None)


async def test_failed_file_gives_its_reason_and_can_be_retried(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    submitted = await _submit(client, LINK)
    await _search(pool)
    await _download(pool, {"type": "item_failed", "error": "fichier introuvable à cette adresse"})

    failed = await _job(client, submitted["id"])
    assert (failed["status"], failed["error"]) == ("failed", "fichier introuvable à cette adresse")

    assert (await client.post(f"/api/jobs/{submitted['id']}/retry")).status_code == 202
    assert (await _job(client, submitted["id"]))["status"] == "in_progress"


async def test_same_link_sent_twice_makes_two_jobs(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    first, second = await _submit(client, LINK), await _submit(client, LINK)
    assert first["id"] != second["id"]
