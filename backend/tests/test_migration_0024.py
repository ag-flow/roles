"""Tests d'intégration de la migration 0024 (ordre des services de transcription)."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator

import asyncpg
import pytest

from tests.services.acquisition.conftest import ADMIN_DSN, MIGRATIONS_DIR, _postgres_reachable


@pytest.fixture
async def conn_0023() -> AsyncIterator[asyncpg.Connection]:
    """Base éphémère arrêtée à 0023."""
    if not await _postgres_reachable():
        pytest.skip("Postgres non joignable via TEST_DATABASE_ADMIN_URL")
    name = f"rb_migtest_{uuid.uuid4().hex[:12]}"
    admin = await asyncpg.connect(dsn=ADMIN_DSN)
    # Identifiant non paramétrable, construit d'un UUID local (cf. test 0013).
    await admin.execute(f'CREATE DATABASE "{name}"')
    conn = await asyncpg.connect(dsn=re.sub(r"/[^/]+$", f"/{name}", ADMIN_DSN))
    try:
        for path in sorted(MIGRATIONS_DIR.glob("[0-9]*.sql")):
            if path.name < "0024":
                await conn.execute(path.read_text(encoding="utf-8"))
        yield conn
    finally:
        await conn.close()
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


async def test_primary_key_becomes_the_first(conn_0023: asyncpg.Connection) -> None:
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    for label, user, primary, age in (
        ("ancienne", mine, False, 3),
        ("sans valeur", mine, None, 2),
        ("primaire", mine, True, 1),
        ("autrui", theirs, False, 1),
    ):
        await conn_0023.execute(
            "INSERT INTO user_transcription_keys "
            "(tenant_id, user_id, provider, label, status, is_primary, created_at) "
            "VALUES ($1, $2, 'deepgram', $3, 'active', $4, now() - make_interval(days => $5))",
            uuid.uuid4(),
            user,
            label,
            primary,
            age,
        )

    sql = (MIGRATIONS_DIR / "0024_transcription_key_priority.sql").read_text(encoding="utf-8")
    await conn_0023.execute(sql)

    rows = await conn_0023.fetch(
        "SELECT label, priority FROM user_transcription_keys ORDER BY user_id = $1 DESC, priority",
        mine,
    )
    assert [tuple(row) for row in rows] == [
        ("primaire", 1),
        ("ancienne", 2),
        ("sans valeur", 3),
        ("autrui", 1),
    ]
