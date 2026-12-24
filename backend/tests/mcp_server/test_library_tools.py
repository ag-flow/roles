"""Outils MCP de consommation : la liste des vidéos, puis leurs textes par blocs."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import pytest

from role_builder.config import settings
from role_builder.db_helpers.scraping_jobs import claim_next_pending_job
from role_builder.services.event_handlers import handle_scraper_event
from tests.mcp_server.test_mcp_server import _call, _refusal, _session
from tests.results_helpers import TENANT_ID, insert_result
from tests.test_jobs import CHANNEL, VIDEO, _discover, _set, _submit, client  # noqa: F401

LIST, READ = "roles__list_videos", "roles__get_results"


async def _found(pool: asyncpg.Pool, *items: dict[str, Any]) -> None:
    """Réponse du téléchargeur à la plus ancienne recherche en attente."""
    job = await claim_next_pending_job("test", pool=pool)
    assert job is not None and job["command"] == "discover"
    await handle_scraper_event({"type": "discovered", "items": list(items)}, job, pool=pool)
    await pool.execute("UPDATE scraping_jobs SET status = 'done' WHERE id = $1", job["id"])


async def _transcribed(
    pool: asyncpg.Pool, item: str, text: str = "Bonjour.", *, age_days: int = 0
) -> str:
    await _set(pool, item, "transcribed")
    item_id = await pool.fetchval("SELECT id FROM source_items WHERE platform_item_id = $1", item)
    created_at = datetime.now(UTC) - timedelta(days=age_days)
    await pool.execute("SELECT ensure_transcription_results_partition($1)", created_at.date())
    words = [{"word": "Bonjour", "start": 0.0, "end": 0.5, "probability": 1.0}]
    segments = [
        {"id": 0, "start": 0.0, "end": 1.5, "text": text, "avg_logprob": None, "words": words},
        {"id": 1, "start": 1.5, "end": 2.0, "text": "Fin.", "avg_logprob": None, "words": []},
    ]
    content = {"schema_version": "1.0", "language": "fr", "segments": segments}
    await insert_result(pool, item_id, created_at=created_at, content=content)
    return str(item_id)


def _tree(page: dict[str, Any]) -> dict[str | None, dict[str, list[str]]]:
    return {
        group["creator"]: {
            platform["platform"]: [video["url"] for video in platform["videos"]]
            for platform in group["platforms"]
        }
        for group in page["creators"]
    }


async def test_videos_are_grouped_by_creator_then_platform(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    """Le même nom sur deux plateformes est un seul producteur."""
    for url in (
        "https://www.instagram.com/Clea_UX/reels/",
        "https://www.youtube.com/watch?v=y1",
        "https://www.tiktok.com/@zoe/video/1",
        "https://www.youtube.com/watch?v=y2",
    ):
        await _submit(client, url)
    await _found(pool, {"id": "i1", "url": "https://www.instagram.com/p/i1/"})
    await _found(pool, {"id": "y1", "url": "https://youtu.be/y1", "creator": "@clea_ux"})
    await _found(pool, {"id": "t1", "url": "https://www.tiktok.com/@zoe/video/1"})
    await _found(pool, {"id": "y2", "url": "https://youtu.be/y2"})

    async with _session(client) as session:
        page = await _call(session, LIST)

    assert _tree(page) == {
        "clea_ux": {
            "instagram": ["https://www.instagram.com/p/i1/"],
            "youtube": ["https://youtu.be/y1"],
        },
        "zoe": {"tiktok": ["https://www.tiktok.com/@zoe/video/1"]},
        None: {"youtube": ["https://youtu.be/y2"]},
    }
    assert (page["counts"], page["next_cursor"]) == ({"in_progress": 4}, None)


async def test_each_video_shows_its_state(client: httpx.AsyncClient, pool: asyncpg.Pool) -> None:
    await _submit(client, CHANNEL)
    await _discover(pool, 4)
    key = await _transcribed(pool, "v0")
    await _transcribed(pool, "v1", age_days=settings.result_retention_days + 1)
    await _set(pool, "v2", "failed", "vidéo privée")

    async with _session(client) as session:
        page = await _call(session, LIST)
        done = await _call(session, LIST, status="succeeded")

    videos = page["creators"][0]["platforms"][0]["videos"]
    assert [(v["title"], v["status"], v["error"]) for v in videos] == [
        ("T0", "succeeded", None),
        ("T1", "expired", None),
        ("T2", "failed", "vidéo privée"),
        ("T3", "in_progress", None),
    ]
    assert page["counts"] == {"succeeded": 1, "expired": 1, "failed": 1, "in_progress": 1}
    assert [v["key"] for v in done["creators"][0]["platforms"][0]["videos"]] == [key]


async def test_link_without_known_video_is_listed_without_key(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    """Une recherche en cours ou échouée ne doit pas passer pour un travail absent."""
    await _submit(client, "https://www.instagram.com/clea_ux/")
    failed = await _submit(client, CHANNEL)
    await pool.execute(
        "UPDATE acquisition_requests SET status = 'failed' WHERE id = $1::uuid", failed["id"]
    )
    await pool.execute(
        "UPDATE scraping_jobs j SET status = 'failed', error = 'chaîne introuvable' "
        "FROM acquisition_requests r WHERE r.source_id = j.source_id AND r.id = $1::uuid",
        failed["id"],
    )

    async with _session(client) as session:
        page = await _call(session, LIST)

    entries = {
        group["creator"]: group["platforms"][0]["videos"][0] for group in page["creators"]
    }
    assert {name: (e["key"], e["status"], e["error"]) for name, e in entries.items()} == {
        "chaine": (None, "failed", "chaîne introuvable"),
        "clea_ux": (None, "in_progress", None),
    }


async def test_paused_job_shows_its_remaining_videos_as_stopped(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    job = await _submit(client, CHANNEL)
    await _discover(pool, 2)
    key = await _transcribed(pool, "v0")
    await client.post(f"/api/jobs/{job['id']}/cancel")

    async with _session(client) as session:
        videos = (await _call(session, LIST))["creators"][0]["platforms"][0]["videos"]
        read = await _call(session, READ, keys=[v["key"] for v in videos])

    assert [(v["status"], v["error"]) for v in videos] == [
        ("succeeded", None),
        ("failed", "CANCELLED"),
    ]
    assert videos[0]["key"] == key
    assert [v["status"] for v in read["videos"]] == ["succeeded", "failed"]


async def test_list_is_paged_and_filtered(client: httpx.AsyncClient, pool: asyncpg.Pool) -> None:
    await _submit(client, CHANNEL)
    await _submit(client, "https://www.tiktok.com/@zoe")
    await _discover(pool, 150)
    await _found(pool, {"id": "t1", "url": "https://www.tiktok.com/@zoe/video/1"})

    async with _session(client) as session:
        first = await _call(session, LIST)
        second = await _call(session, LIST, cursor=first["next_cursor"])
        by_name = await _call(session, LIST, creator="@Zoe")
        by_platform = await _call(session, LIST, platform="tiktok")
        nobody = await _call(session, LIST, creator="personne")

    keys = [
        video["key"]
        for page in (first, second)
        for group in page["creators"]
        for platform in group["platforms"]
        for video in platform["videos"]
    ]
    assert second["next_cursor"] is None
    assert len(set(keys)) == len(keys) == 151
    assert first["counts"] == second["counts"] == {"in_progress": 151}
    assert by_name == by_platform
    assert _tree(by_name) == {"zoe": {"tiktok": ["https://www.tiktok.com/@zoe/video/1"]}}
    assert (nobody["creators"], nobody["counts"]) == ([], {})


async def test_videos_finished_between_two_pages_hide_no_other(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _submit(client, CHANNEL)
    await _discover(pool, 120)

    async with _session(client) as session:
        first = await _call(session, LIST, status="in_progress")
        for n in range(10):
            await _transcribed(pool, f"v{n}")
        second = await _call(
            session, LIST, status="in_progress", cursor=first["next_cursor"]
        )

    titles = [v["title"] for v in second["creators"][0]["platforms"][0]["videos"]]
    assert titles == [f"T{n}" for n in range(100, 120)]


async def test_pages_follow_dates_and_unknown_creators(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    """Le repère de page traverse les vidéos sans date et sans producteur."""
    await _submit(client, "https://www.youtube.com/playlist?list=PL1")
    items = [
        {
            "id": f"v{n:03}",
            "url": f"https://youtu.be/v{n:03}",
            "creator": None if n % 3 == 0 else "zoe",
            "published_at": None if n % 2 else f"2026-01-01T00:{n // 60:02}:{n % 60:02}Z",
        }
        for n in range(230)
    ]
    await _found(pool, *items)

    async with _session(client) as session:
        urls, cursor = [], None
        while True:
            page = await _call(session, LIST, cursor=cursor)
            urls += [url for p in _tree(page).values() for urls_ in p.values() for url in urls_]
            if (cursor := page["next_cursor"]) is None:
                break

    def place(item: dict[str, Any]) -> tuple[Any, ...]:
        n = int(item["id"][1:])
        return (item["creator"] is None, item["published_at"] is None, n if n % 2 else -n)

    assert urls == [item["url"] for item in sorted(items, key=place)]


@pytest.mark.parametrize("cursor", ["n'importe quoi", "e30=", "é"])
async def test_forged_cursor_is_refused(
    client: httpx.AsyncClient, pool: asyncpg.Pool, cursor: str
) -> None:
    async with _session(client) as session:
        assert "INVALID_CURSOR" in await _refusal(session, LIST, cursor=cursor)


async def test_texts_are_read_by_blocks_of_ten_in_the_given_order(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _submit(client, CHANNEL)
    await _discover(pool, 12)
    keys = [await _transcribed(pool, f"v{n}", f"Texte {n}.") for n in reversed(range(12))]

    async with _session(client) as session:
        # Une clé répétée n'est rendue qu'une fois.
        first = await _call(session, READ, keys=[*keys, keys[0]])
        second = await _call(session, READ, keys=keys, offset=first["next_offset"])

    assert (len(first["videos"]), first["next_offset"]) == (10, 10)
    assert (len(second["videos"]), second["next_offset"]) == (2, None)
    assert [v["key"] for v in first["videos"] + second["videos"]] == keys
    video = first["videos"][0]
    assert (video["text"], video["language"]) == ("Texte 11. Fin.", "fr")
    assert (video["creator"], video["platform"]) == ("chaine", "youtube")
    assert video["expires_at"] is not None


async def test_timestamps_are_given_on_request(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _submit(client)
    await _discover(pool, 1)
    key = await _transcribed(pool, "v0")

    async with _session(client) as session:
        video = (await _call(session, READ, keys=[key], timestamps=True))["videos"][0]

    assert video["text"] == "[0:00:00] Bonjour.\n[0:00:01] Fin."


async def test_long_texts_shorten_the_block_without_losing_any(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _submit(client, CHANNEL)
    await _discover(pool, 3)
    keys = [await _transcribed(pool, f"v{n}", "x" * 40_000) for n in range(3)]
    keys.append(await _transcribed(pool, "v0", "x" * 90_000))

    async with _session(client) as session:
        read, offset = [], 0
        while offset is not None:
            block = await _call(session, READ, keys=keys, offset=offset)
            # Plus long que la limite à lui seul, un texte part quand même, seul.
            assert len(block["videos"]) == 1
            read += [video["key"] for video in block["videos"]]
            offset = block["next_offset"]

    assert read == keys[:3]


async def test_unavailable_keys_do_not_block_the_others(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _submit(client, CHANNEL)
    await _discover(pool, 4)
    ready = await _transcribed(pool, "v0")
    expired = await _transcribed(pool, "v1", age_days=settings.result_retention_days + 1)
    await _set(pool, "v2", "failed", "vidéo privée")
    failed, waiting = [
        str(await pool.fetchval("SELECT id FROM source_items WHERE platform_item_id = $1", item))
        for item in ("v2", "v3")
    ]
    unknown = str(uuid4())

    async with _session(client) as session:
        block = await _call(session, READ, keys=[unknown, expired, failed, waiting, ready])

    assert [(v["status"], v["error"], v["text"]) for v in block["videos"]] == [
        ("unknown", None, None),
        ("expired", None, None),
        ("failed", "vidéo privée", None),
        ("in_progress", None, None),
        ("succeeded", None, "Bonjour. Fin."),
    ]


async def test_videos_of_someone_else_are_neither_listed_nor_read(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _submit(client, VIDEO)
    await _discover(pool, 1)
    key = await _transcribed(pool, "v0")
    await pool.execute("UPDATE acquisition_requests SET user_id = $1", uuid4())

    async with _session(client) as session:
        page = await _call(session, LIST)
        block = await _call(session, READ, keys=[key])

    assert (page["creators"], page["counts"]) == ([], {})
    assert [(v["status"], v["url"], v["text"]) for v in block["videos"]] == [
        ("unknown", None, None)
    ]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        (LIST, {"platform": "vimeo"}),
        (LIST, {"status": "fini"}),
        (LIST, {"creator": ""}),
        (LIST, {"creator": " @"}),
        (READ, {"keys": [str(uuid4())], "offset": -1}),
        (READ, {"keys": []}),
        (READ, {"keys": ["pas-une-clé"]}),
        (READ, {"keys": [str(uuid4()) for _ in range(501)]}),
    ],
)
async def test_invalid_arguments_are_refused(
    client: httpx.AsyncClient, pool: asyncpg.Pool, tool: str, arguments: dict[str, Any]
) -> None:
    async with _session(client) as session:
        assert "validation error" in await _refusal(session, tool, **arguments)


async def test_date_and_caption_come_with_the_download(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    """La liste d'une chaîne YouTube n'a qu'une date approchée, et pas de description."""
    await _submit(client, CHANNEL)
    await _found(
        pool,
        {"id": "v0", "url": "https://youtu.be/v0", "published_at": "2026-01-01T00:00:00Z"},
        {"id": "v1", "url": "https://youtu.be/v1", "caption": "déjà connue\x00"},
    )
    source_id = await pool.fetchval("SELECT id FROM sources")
    job = {"id": uuid4(), "source_id": source_id, "tenant_id": TENANT_ID}
    details = {"caption": "Astuce 1", "published_at": "2025-06-01T10:00:00Z", "creator": "@Autre"}
    await handle_scraper_event(
        {"type": "item_failed", "item_id": "v0", "error": "pas de son", "details": details},
        job,
        pool=pool,
    )
    empty = dict.fromkeys(details)
    await handle_scraper_event(
        {"type": "item_failed", "item_id": "v1", "error": "x", "details": empty}, job, pool=pool
    )

    async with _session(client) as session:
        page = await _call(session, LIST)
        listed = [v for g in page["creators"] for p in g["platforms"] for v in p["videos"]]
        read = await _call(session, READ, keys=[v["key"] for v in listed])

    assert [(v["published_at"], v["status"]) for v in listed] == [
        ("2025-06-01T10:00:00Z", "failed"),
        (None, "failed"),
    ]
    assert [(v["creator"], v["published_at"], v["caption"]) for v in read["videos"]] == [
        # Un producteur déjà connu reste : la vidéo quitterait sinon son groupe.
        ("chaine", "2025-06-01T10:00:00Z", "Astuce 1"),
        ("chaine", None, "déjà connue"),
    ]


async def test_downloads_do_not_move_videos_between_two_pages(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    """La date exacte, connue au téléchargement, ne change pas la place dans la liste."""
    await _submit(client, CHANNEL)
    await _found(
        pool,
        *(
            {
                "id": f"v{n:03}",
                "url": f"https://youtu.be/v{n:03}",
                "published_at": f"2026-01-01T00:{59 - n // 60:02}:{59 - n % 60:02}Z",
            }
            for n in range(150)
        ),
    )
    source_id = await pool.fetchval("SELECT id FROM sources")
    job = {"id": uuid4(), "source_id": source_id, "tenant_id": TENANT_ID}

    async with _session(client) as session:
        first = await _call(session, LIST)
        for item, date in (("v120", "2026-06-01T00:00:00Z"), ("v010", "2020-01-01T00:00:00Z")):
            details = {"caption": None, "published_at": date, "creator": "UCabc"}
            await handle_scraper_event(
                {"type": "item_failed", "item_id": item, "error": "x", "details": details},
                job,
                pool=pool,
            )
        second = await _call(session, LIST, cursor=first["next_cursor"])

    videos = second["creators"][0]["platforms"][0]["videos"]
    assert [v["url"][-4:] for v in videos] == [f"v{n:03}" for n in range(100, 150)]
    assert videos[20]["published_at"] == "2026-06-01T00:00:00Z"
