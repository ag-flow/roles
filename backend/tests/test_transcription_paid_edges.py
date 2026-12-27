"""Ce qui est payé reste compté, même quand une écriture voisine échoue."""

# ruff: noqa: F811 — la fixture `pool` est importée puis reçue en paramètre.
from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from role_builder.db_helpers import transcription_keys as keys
from role_builder.db_helpers import transcription_launches
from role_builder.services.transcription import openai_whisper, paid_write
from role_builder.services.transcription.errors import KeyExhaustedError
from role_builder.services.transcription.transcriber import MAX_ATTEMPTS
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.transcription_helpers import (  # noqa: F401
    Services,
    add_key,
    add_video,
    job_state,
    launches,
    services,
    spend,
    work,
)


async def test_paid_part_is_counted_even_if_the_key_cannot_be_set_aside(
    pool: asyncpg.Pool, services: Services, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_id = await add_key(pool, provider="openai-whisper")
    job_id = await add_video(pool, tmp_path)

    async def half(*_: Any, on_started: Callable[[None], Awaitable[None]], **__: Any) -> None:
        await on_started(None)
        error = KeyExhaustedError("plus de crédit chez OpenAI")
        error.billed_usd = 0.36
        raise error

    async def cut(*_: Any, **__: Any) -> None:
        raise ConnectionRefusedError

    monkeypatch.setattr(openai_whisper, "transcribe", half)
    monkeypatch.setattr(keys, "mark_exhausted", cut)

    await work(pool)

    assert (await job_state(pool, job_id))["job"] == "pending"
    assert await spend(pool, key_id) == pytest.approx(0.36)


@pytest.mark.parametrize("silent", [False, True])
async def test_uncounted_launch_never_costs_the_text(
    pool: asyncpg.Pool,
    services: Services,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    silent: bool,
) -> None:
    monkeypatch.setattr(paid_write, "FIRST_DELAY_S", 0)
    key_id = await add_key(pool, provider="deepgram")
    job_id = await add_video(pool, tmp_path)
    if silent:
        services.deepgram.utterances = []
    errors = [ConnectionRefusedError(), asyncpg.UndefinedColumnError("colonne")]

    async def refuse(*_: Any, **__: Any) -> None:
        raise errors.pop(0)

    monkeypatch.setattr(transcription_launches, "db_record_launch", refuse)

    await work(pool)

    assert (await job_state(pool, job_id))["job"] == ("failed" if silent else "done")
    assert await spend(pool, key_id) == pytest.approx(0.156)
    assert errors == []


async def test_text_refused_to_the_end_is_counted_once(
    pool: asyncpg.Pool, services: Services, tmp_path: Path
) -> None:
    key_id = await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    await pool.execute(
        "ALTER TABLE transcription_results ADD CONSTRAINT jamais CHECK (provider = '')"
    )

    for attempt in range(MAX_ATTEMPTS):
        assert await spend(pool, key_id) == 0, attempt
        await pool.execute("UPDATE transcription_jobs SET next_attempt_at = NULL")
        await work(pool)

    assert (await job_state(pool, job_id))["job"] == "failed"
    assert await spend(pool, key_id) == pytest.approx(0.105)
    assert len(services.assemblyai.requests) == 1
