"""Ordre des services : le premier tant qu'il a un worker libre, puis le suivant."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

import asyncpg

from role_builder.db_helpers.transcription_keys import db_set_order, list_keys_for_user
from role_builder.db_helpers.transcription_queue import db_claim_next
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.transcription_helpers import (  # noqa: F401
    USER,
    Services,
    add_key,
    add_video,
    services,
)

RATES = {"assemblyai": 0.21, "deepgram": 0.32, "openai-whisper": 0.36}


async def _claims(pool: asyncpg.Pool, count: int) -> list[UUID | None]:
    """Clés retenues par des prises successives dont aucune ne se termine."""
    jobs = [await db_claim_next(RATES, running=[], pool=pool) for _ in range(count)]
    return [job["key_id"] if job else None for job in jobs]


async def test_next_service_is_used_only_once_the_first_is_full(
    pool: asyncpg.Pool, services: Services, tmp_path: Path
) -> None:
    first = await add_key(pool, provider="openai-whisper", workers_count=2)
    second = await add_key(pool, provider="deepgram")
    third = await add_key(pool)
    for _ in range(5):
        await add_video(pool, tmp_path)

    assert await _claims(pool, 5) == [first, first, second, third, None]


async def test_changing_the_order_changes_who_is_used_first(
    pool: asyncpg.Pool, services: Services, tmp_path: Path
) -> None:
    older, newer = await add_key(pool), await add_key(pool, provider="deepgram")
    for _ in range(2):
        await add_video(pool, tmp_path)

    assert await db_set_order([newer, older], user_id=USER, pool=pool)

    assert [key["id"] for key in await list_keys_for_user(USER, pool=pool)] == [newer, older]
    assert await _claims(pool, 2) == [newer, older]


async def test_order_must_name_every_key_of_the_person_once(
    pool: asyncpg.Pool, services: Services
) -> None:
    mine = [await add_key(pool) for _ in range(2)]
    theirs = await add_key(pool, user=uuid4())

    for wrong in ([mine[0]], [*mine, theirs], [mine[1], mine[1]], [mine[1], mine[0], mine[0]]):
        assert not await db_set_order(wrong, user_id=USER, pool=pool)

    assert [key["id"] for key in await list_keys_for_user(USER, pool=pool)] == mine


async def test_service_at_its_rate_leaves_room_for_the_next(
    pool: asyncpg.Pool, services: Services, tmp_path: Path
) -> None:
    first = await add_key(pool, workers_count=5, rate_limit_jobs=1, rate_limit_period_s=300)
    second = await add_key(pool, provider="deepgram")
    for _ in range(2):
        await add_video(pool, tmp_path)

    assert await _claims(pool, 2) == [first, second]


async def test_paid_request_waits_for_its_key_rather_than_pay_another(
    pool: asyncpg.Pool, services: Services, tmp_path: Path
) -> None:
    payer = await add_key(pool)
    await add_key(pool, provider="deepgram")
    await add_video(pool, tmp_path)
    assert await _claims(pool, 1) == [payer]
    paid = await add_video(pool, tmp_path)
    await pool.execute(
        "UPDATE transcription_jobs SET provider_job_id = 't1', transcription_key_id = $2 "
        "WHERE id = $1",
        paid,
        payer,
    )

    assert await _claims(pool, 1) == [None]


async def test_running_work_is_estimated_at_the_rate_of_its_own_service(
    pool: asyncpg.Pool, services: Services, tmp_path: Path
) -> None:
    key_id = await add_key(pool, workers_count=5, monthly_cap_usd=0.5)
    for _ in range(4):
        await add_video(pool, tmp_path)
    await pool.execute("UPDATE source_items SET duration_s = 3600")

    # 0,21 $ chacune : la troisième part à 0,42 $, la quatrième trouverait 0,63 $.
    assert await _claims(pool, 4) == [key_id, key_id, key_id, None]
