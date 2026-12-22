"""Tests d'intégration de la migration 0016 (retrait des clefs d'objet S3)."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator

import asyncpg
import pytest

from tests.results_helpers import seed_item
from tests.services.acquisition.conftest import ADMIN_DSN, MIGRATIONS_DIR, _postgres_reachable


@pytest.fixture
async def conn_0015() -> AsyncIterator[asyncpg.Connection]:
    """Base éphémère arrêtée à 0015."""
    if not await _postgres_reachable():
        pytest.skip("Postgres non joignable via TEST_DATABASE_ADMIN_URL")
    name = f"rb_migtest_{uuid.uuid4().hex[:12]}"
    admin = await asyncpg.connect(dsn=ADMIN_DSN)
    # Identifiant non paramétrable, construit d'un UUID local (cf. test 0013).
    await admin.execute(f'CREATE DATABASE "{name}"')
    conn = await asyncpg.connect(dsn=re.sub(r"/[^/]+$", f"/{name}", ADMIN_DSN))
    try:
        for path in sorted(MIGRATIONS_DIR.glob("[0-9]*.sql")):
            if path.name < "0016":
                await conn.execute(path.read_text(encoding="utf-8"))
        yield conn
    finally:
        await conn.close()
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


async def test_s3_keys_are_dropped_and_rows_survive(conn_0015: asyncpg.Connection) -> None:
    item_id = await seed_item(conn_0015)
    await conn_0015.execute(
        "UPDATE source_items SET transcript_s3_key = 'x.json' WHERE id = $1", item_id
    )
    job_id = await conn_0015.fetchval(
        "INSERT INTO transcription_jobs "
        "(source_item_id, tenant_id, audio_path, worker_pool_id, status, result_s3_key) "
        "SELECT id, tenant_id, '/a.mp3', 'shared_default', 'done', 'x.json' "
        "FROM source_items WHERE id = $1 RETURNING id",
        item_id,
    )

    sql = (MIGRATIONS_DIR / "0016_drop_s3_keys.sql").read_text(encoding="utf-8")
    await conn_0015.execute(sql)

    item = await conn_0015.fetchrow("SELECT * FROM source_items WHERE id = $1", item_id)
    job = await conn_0015.fetchrow("SELECT * FROM transcription_jobs WHERE id = $1", job_id)
    assert item["status"] == "transcribed"
    assert job["status"] == "done"
    assert "transcript_s3_key" not in item
    assert "result_s3_key" not in job
