"""Tests d'intégration de la migration 0015 (retrait du dépôt docflow)."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator

import asyncpg
import pytest

from tests.results_helpers import seed_item
from tests.services.acquisition.conftest import ADMIN_DSN, MIGRATIONS_DIR, _postgres_reachable


@pytest.fixture
async def conn_0014() -> AsyncIterator[asyncpg.Connection]:
    """Base éphémère arrêtée à 0014, avec des lignes possibles d'avant 0015."""
    if not await _postgres_reachable():
        pytest.skip("Postgres non joignable via TEST_DATABASE_ADMIN_URL")
    name = f"rb_migtest_{uuid.uuid4().hex[:12]}"
    admin = await asyncpg.connect(dsn=ADMIN_DSN)
    # Identifiant non paramétrable, construit d'un UUID local (cf. test 0013).
    await admin.execute(f'CREATE DATABASE "{name}"')
    conn = await asyncpg.connect(dsn=re.sub(r"/[^/]+$", f"/{name}", ADMIN_DSN))
    try:
        for path in sorted(MIGRATIONS_DIR.glob("[0-9]*.sql")):
            if path.name < "0015":
                await conn.execute(path.read_text(encoding="utf-8"))
        yield conn
    finally:
        await conn.close()
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


async def _apply_0015(conn: asyncpg.Connection) -> None:
    sql = (MIGRATIONS_DIR / "0015_drop_docflow_deposit.sql").read_text(encoding="utf-8")
    await conn.execute(sql)


async def test_deposit_statuses_become_transcribed(conn_0014: asyncpg.Connection) -> None:
    moved = [await seed_item(conn_0014, status=s) for s in ("depositing", "deposited")]
    untouched = await seed_item(conn_0014, status="failed")

    await _apply_0015(conn_0014)

    rows = await conn_0014.fetch("SELECT id, status FROM source_items")
    assert {r["id"]: r["status"] for r in rows} == {
        moved[0]: "transcribed",
        moved[1]: "transcribed",
        untouched: "failed",
    }


async def test_deposit_objects_are_gone(conn_0014: asyncpg.Connection) -> None:
    await _apply_0015(conn_0014)

    assert await conn_0014.fetchval("SELECT to_regclass('corpus_pull_cursors')") is None
    remaining = await conn_0014.fetchval(
        "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public' "
        "AND column_name IN ('docflow_doc_id', 'docflow_slug', 'deposited_at', 'docflow_target')"
    )
    assert remaining == 0
