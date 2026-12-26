"""Nom du producteur lu dans une adresse, et sa reprise pour l'existant (migration 0029)."""

# ruff: noqa: F811 — la fixture `pool` est importée puis reçue en paramètre.
from __future__ import annotations

import asyncpg
import pytest

from role_builder.creators import creator_from_url
from tests.results_helpers import TENANT_ID
from tests.services.acquisition.conftest import MIGRATIONS_DIR, pool  # noqa: F401

ADDRESSES = [
    ("youtube", "https://www.youtube.com/@Clea.UX/videos", "clea.ux"),
    ("youtube", "https://youtube.com/@clea?si=x", "clea"),
    ("youtube", "https://www.youtube.com/watch?v=@abc", None),
    ("youtube", "https://www.youtube.com/playlist?list=PL1", None),
    ("tiktok", "https://www.tiktok.com/@zoe/video/1", "zoe"),
    ("tiktok", "https://vm.tiktok.com/ZM1/", None),
    ("instagram", "https://www.instagram.com/Clea_UX/reels/", "clea_ux"),
    ("instagram", "https://instagram.com/clea_ux?hl=fr", "clea_ux"),
    ("instagram", "https://www.instagram.com/reel/abc/", None),
    ("instagram", "https://www.instagram.com/", None),
]


@pytest.mark.parametrize(
    ("platform", "url", "creator"),
    [
        *ADDRESSES,
        ("youtube", "https://www.youtube.com/@Cl%C3%A9a", "cléa"),
        ("youtube", "https://www.youtube.com/@a%00b", None),
        # Un site quelconque ne nomme personne, même avec un « @ » dans son adresse.
        ("web", "https://exemple.fr/@bob/v.mp4", None),
    ],
)
def test_creator_is_read_in_the_address(platform: str, url: str, creator: str | None) -> None:
    assert creator_from_url(platform, url) == creator


async def test_known_links_get_their_creator(pool: asyncpg.Pool) -> None:
    for platform, url, _ in ADDRESSES:
        await pool.execute(
            "INSERT INTO sources (tenant_id, platform, source_type, url) VALUES ($1, $2, 'x', $3)",
            TENANT_ID,
            platform,
            url,
        )
    await pool.execute((MIGRATIONS_DIR / "0029_video_creator.sql").read_text(encoding="utf-8"))

    rows = await pool.fetch("SELECT url, creator FROM sources")
    assert dict(map(tuple, rows)) == {url: creator for _, url, creator in ADDRESSES}


async def test_encoded_names_are_made_readable(pool: asyncpg.Pool) -> None:
    """La 0029 avait recopié l'adresse telle quelle, et les vidéos en ont hérité."""
    names = {
        "cl%c3%a9auxdesigner": "cléauxdesigner",
        "%c3%89lo": "élo",
        "clea_ux": "clea_ux",
        "cléa%20b": "cléa b",
        "100%": "100%",
        "a%ff": "a%ff",
        "a%00b": "a%00b",
    }
    for name in names:
        source_id = await pool.fetchval(
            "INSERT INTO sources (tenant_id, platform, source_type, url, creator) "
            "VALUES ($1, 'youtube', 'channel', 'u', $2) RETURNING id",
            TENANT_ID,
            name,
        )
        await pool.execute(
            "INSERT INTO source_items (source_id, tenant_id, platform_item_id, status, creator) "
            "VALUES ($1, $2, 'v', 'transcribed', $3)",
            source_id,
            TENANT_ID,
            name,
        )
    sql = (MIGRATIONS_DIR / "0033_readable_creators.sql").read_text(encoding="utf-8")
    await pool.execute(sql)
    await pool.execute(sql)

    for table in ("sources", "source_items"):
        rows = await pool.fetch(f"SELECT creator FROM {table}")
        assert sorted(row["creator"] for row in rows) == sorted(names.values())
