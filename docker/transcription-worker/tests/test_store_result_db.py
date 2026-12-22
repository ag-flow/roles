"""store_result sur un PostgreSQL réel : l'atomicité ne se prouve pas avec un stub.

Skip si TEST_DATABASE_ADMIN_URL n'est pas joignable (la CI en fournit un).
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest

from worker.db import mark_job_failed, store_result

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "migrations"
ADMIN_DSN = os.environ.get(
    "TEST_DATABASE_ADMIN_URL",
    "postgresql://rb:changeme_in_real_env@localhost:5432/postgres",
)
TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")
PIVOT: dict[str, Any] = {"schema_version": "1.0", "segments": [{"id": 0, "text": "bonjour"}]}


@pytest.fixture
async def pool() -> AsyncIterator[asyncpg.Pool]:
    try:
        admin = await asyncpg.connect(dsn=ADMIN_DSN, timeout=2)
    except (OSError, asyncpg.PostgresError):
        pytest.skip("Postgres non joignable via TEST_DATABASE_ADMIN_URL")
    name = f"rb_wrktest_{uuid4().hex[:12]}"
    # Un identifiant SQL ne se paramètre pas ; celui-ci vient d'un UUID local.
    await admin.execute(f'CREATE DATABASE "{name}"')
    created = await asyncpg.create_pool(
        dsn=re.sub(r"/[^/]+$", f"/{name}", ADMIN_DSN), min_size=1, max_size=2
    )
    try:
        for path in sorted(MIGRATIONS_DIR.glob("[0-9]*.sql")):
            await created.execute(path.read_text(encoding="utf-8"))
        yield created
    finally:
        await created.close()
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


async def _seed_job(pool: asyncpg.Pool, *, status: str = "claimed") -> tuple[UUID, UUID]:
    source_id = await pool.fetchval(
        "INSERT INTO sources (tenant_id, platform, source_type, url) "
        "VALUES ($1, 'youtube', 'video', 'https://youtube.com/watch?v=x') RETURNING id",
        TENANT_ID,
    )
    item_id = await pool.fetchval(
        "INSERT INTO source_items (source_id, tenant_id, platform_item_id, status) "
        "VALUES ($1, $2, 'x', 'queued_transcription') RETURNING id",
        source_id, TENANT_ID,
    )
    job_id = await pool.fetchval(
        "INSERT INTO transcription_jobs "
        "(source_item_id, tenant_id, audio_path, worker_pool_id, status) "
        "VALUES ($1, $2, '/a.mp3', 'shared_default', $3) RETURNING id",
        item_id, TENANT_ID, status,
    )
    return job_id, item_id


async def _store(pool: asyncpg.Pool, job_id: UUID, content: dict[str, Any] = PIVOT) -> bool:
    return await store_result(
        job_id, content=content, provider_used="openai-whisper",
        cost_estimate_usd=0.012, cost_actual_usd=None, pool=pool,
    )


async def _state(pool: asyncpg.Pool, job_id: UUID, item_id: UUID) -> tuple[str, str, int]:
    return (
        await pool.fetchval("SELECT status FROM transcription_jobs WHERE id = $1", job_id),
        await pool.fetchval("SELECT status FROM source_items WHERE id = $1", item_id),
        await pool.fetchval("SELECT count(*) FROM transcription_results"),
    )


@pytest.mark.parametrize("status", ["claimed", "processing"])
async def test_store_result_writes_result_job_and_item_together(
    pool: asyncpg.Pool, status: str
) -> None:
    job_id, item_id = await _seed_job(pool, status=status)

    assert await _store(pool, job_id) is True

    assert await _state(pool, job_id, item_id) == ("done", "transcribed", 1)
    row = await pool.fetchrow("SELECT * FROM transcription_results")
    assert (row["source_item_id"], row["tenant_id"]) == (item_id, TENANT_ID)
    assert (row["provider"], json.loads(row["content"])) == ("openai-whisper", PIVOT)
    job = await pool.fetchrow("SELECT * FROM transcription_jobs WHERE id = $1", job_id)
    assert job["provider_used"] == "openai-whisper"
    assert job["cost_estimate_usd"] == pytest.approx(0.012)
    assert job["completed_at"] is not None


async def test_failed_insert_leaves_job_and_item_untouched(pool: asyncpg.Pool) -> None:
    """Le job est mis à jour AVANT l'insertion : sans transaction il resterait `done`."""
    job_id, item_id = await _seed_job(pool)
    await pool.execute(
        "ALTER TABLE transcription_results ADD CONSTRAINT panne CHECK (provider = 'jamais')"
    )

    with pytest.raises(asyncpg.CheckViolationError):
        await _store(pool, job_id)

    assert await _state(pool, job_id, item_id) == ("claimed", "queued_transcription", 0)


async def test_cancelled_job_is_not_overwritten(pool: asyncpg.Pool) -> None:
    job_id, item_id = await _seed_job(pool, status="cancelled")

    assert await _store(pool, job_id) is False

    assert await _state(pool, job_id, item_id) == ("cancelled", "queued_transcription", 0)


async def test_nul_character_and_nan_are_stored(pool: asyncpg.Pool) -> None:
    job_id, _ = await _seed_job(pool)

    await _store(pool, job_id, {"text": "a\u0000b", "avg_logprob": float("nan")})

    raw = await pool.fetchval("SELECT content FROM transcription_results")
    assert json.loads(raw) == {"text": "ab", "avg_logprob": None}


async def _fail(pool: asyncpg.Pool, job_id: UUID) -> None:
    await mark_job_failed(job_id, error="boom", error_history_entry={"message": "boom"}, pool=pool)


async def test_failure_after_cancellation_keeps_job_cancelled(pool: asyncpg.Pool) -> None:
    job_id, _ = await _seed_job(pool, status="cancelled")

    await _fail(pool, job_id)

    job = await pool.fetchrow("SELECT * FROM transcription_jobs WHERE id = $1", job_id)
    assert (job["status"], job["error"], job["attempts"]) == ("cancelled", None, 0)


async def test_failure_of_a_running_job_marks_it_failed(pool: asyncpg.Pool) -> None:
    job_id, _ = await _seed_job(pool)

    await _fail(pool, job_id)

    job = await pool.fetchrow("SELECT * FROM transcription_jobs WHERE id = $1", job_id)
    assert (job["status"], job["error"]) == ("failed", "boom")


async def test_storing_twice_succeeds_without_duplicating_the_result(pool: asyncpg.Pool) -> None:
    """Connexion perdue pendant le COMMIT : le nouvel essai trouve le travail déjà fait."""
    job_id, item_id = await _seed_job(pool)
    await _store(pool, job_id)

    assert await _store(pool, job_id) is True

    assert await _state(pool, job_id, item_id) == ("done", "transcribed", 1)
