"""Un transcript payé survit à une coupure de la base."""

# ruff: noqa: F811 — la fixture `pool` est importée puis reçue en paramètre.
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
import structlog

from role_builder.db_helpers import transcription_queue as queue
from role_builder.services.transcription import paid_write
from role_builder.services.transcription.transcriber import Transcriber
from tests.cuttable_database import CuttableDatabase, cuttable
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.transcription_helpers import (  # noqa: F401
    Services,
    add_key,
    add_video,
    files_in,
    job_state,
    launches,
    services,
    spend,
    work,
)

HALF_HOUR = {"deepgram": 0.156, "openai-whisper": 0.18, "assemblyai": 0.105}


@pytest.fixture
async def database(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[CuttableDatabase]:
    monkeypatch.setattr(paid_write, "FIRST_DELAY_S", 0.02)
    async with cuttable(pool) as database:
        yield database


def _after_answer(services: Services, provider: str, then: Callable[[], None]) -> None:
    """Appelle `then` juste après la première réponse payante du service."""
    name = {"openai-whisper": "openai"}.get(provider, provider)
    fake: Callable[[httpx.Request], Awaitable[httpx.Response]] = getattr(services, name)
    paid = {"assemblyai": "/v2/transcript"}.get(provider)
    done = False

    async def answer(request: httpx.Request) -> httpx.Response:
        nonlocal done
        response = await fake(request)
        if not done and paid in (None, request.url.path):
            done = True
            then()
        return response

    setattr(services, name, answer)


async def _start(database: CuttableDatabase) -> Transcriber:
    transcriber = Transcriber(pool=database.pool)
    await transcriber.start_ready_jobs()
    return transcriber


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not condition():  # noqa: ASYNC110 — l'état observé n'a pas d'événement à attendre
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("provider", ["deepgram", "openai-whisper", "assemblyai"])
async def test_text_received_during_an_outage_is_stored_and_paid_once(
    pool: asyncpg.Pool,
    database: CuttableDatabase,
    services: Services,
    tmp_path: Path,
    provider: str,
) -> None:
    sent = {
        "deepgram": services.deepgram.uploaded,
        "openai-whisper": services.openai.bodies,
        "assemblyai": services.assemblyai.requests,
    }[provider]
    key_id = await add_key(pool, provider=provider)
    job_id = await add_video(pool, tmp_path)
    _after_answer(services, provider, database.cut)
    transcriber = await _start(database)
    await _until(lambda: database.refused >= 3)
    # Pendant la coupure, le job reste à cette tâche, et l'audio sur le disque.
    assert transcriber.running_jobs == [job_id]
    assert len(files_in(tmp_path)) == 1

    database.restore()
    await transcriber.start_ready_jobs()
    await transcriber.wait_running()

    state = await job_state(pool, job_id)
    assert (state["job"], state["video"], state["attempts"]) == ("done", "transcribed", 0)
    assert await pool.fetchval("SELECT count(*) FROM transcription_results") == 1
    assert len(sent) == 1
    assert await spend(pool, key_id) == pytest.approx(HALF_HOUR[provider])
    assert await launches(pool) == 1


async def test_answer_lost_after_the_commit_is_not_counted_twice(
    pool: asyncpg.Pool,
    database: CuttableDatabase,
    services: Services,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La base valide puis tombe : vu d'ici, impossible de le distinguer d'un échec."""
    key_id = await add_key(pool, provider="deepgram")
    job_id = await add_video(pool, tmp_path)
    store, calls = queue.db_store_result, 0

    async def lose_first_answer(*args: Any, **kwargs: Any) -> bool:
        nonlocal calls
        calls += 1
        stored = await store(*args, **kwargs)
        if calls == 1:
            raise asyncpg.ConnectionDoesNotExistError("connexion perdue")
        return stored

    monkeypatch.setattr(queue, "db_store_result", lose_first_answer)

    with structlog.testing.capture_logs() as logs:
        await work(database.pool)

    assert calls == 2
    assert (await job_state(pool, job_id))["job"] == "done"
    assert await spend(pool, key_id) == pytest.approx(HALF_HOUR["deepgram"])
    assert await pool.fetchval("SELECT count(*) FROM transcription_results") == 1
    assert "transcriber.job_done" in [line["event"] for line in logs]


async def test_silent_video_paid_during_an_outage_is_not_sent_again(
    pool: asyncpg.Pool, database: CuttableDatabase, services: Services, tmp_path: Path
) -> None:
    key_id = await add_key(pool, provider="deepgram")
    job_id = await add_video(pool, tmp_path)
    deepgram = services.deepgram
    deepgram.utterances = []
    _after_answer(services, "deepgram", database.cut)
    transcriber = await _start(database)
    await _until(lambda: database.refused >= 3)

    database.restore()
    await transcriber.wait_running()
    await work(pool)

    state = await job_state(pool, job_id)
    assert (state["job"], state["error"]) == ("failed", "aucune parole détectée dans cette vidéo")
    assert len(deepgram.uploaded) == 1
    assert await spend(pool, key_id) == pytest.approx(HALF_HOUR["deepgram"])


async def test_text_the_database_refuses_is_neither_retried_nor_sent_again(
    pool: asyncpg.Pool, database: CuttableDatabase, services: Services, tmp_path: Path
) -> None:
    key_id = await add_key(pool, provider="deepgram")
    job_id = await add_video(pool, tmp_path)
    await pool.execute(
        "ALTER TABLE transcription_results ADD CONSTRAINT jamais CHECK (provider = '')"
    )

    with structlog.testing.capture_logs() as logs:
        await work(database.pool)
        await pool.execute("UPDATE transcription_jobs SET next_attempt_at = NULL")
        await work(database.pool)

    state = await job_state(pool, job_id)
    assert (state["job"], state["error"]) == (
        "failed",
        "transcript reçu, mais impossible à enregistrer",
    )
    assert len(services.deepgram.uploaded) == 1
    assert await spend(pool, key_id) == pytest.approx(HALF_HOUR["deepgram"])
    events = [line["event"] for line in logs]
    assert "transcriber.database_down" not in events
    assert events.count("transcriber.result_refused") == 1


async def test_endless_outage_is_given_up_with_its_cost(
    pool: asyncpg.Pool,
    database: CuttableDatabase,
    services: Services,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(paid_write, "GIVE_UP_S", 0.3)
    await add_key(pool, provider="deepgram")
    job_id = await add_video(pool, tmp_path)
    _after_answer(services, "deepgram", database.cut)

    with structlog.testing.capture_logs() as logs:
        transcriber = await _start(database)
        await asyncio.gather(transcriber.wait_running(), return_exceptions=True)

    [lost] = [line for line in logs if line["event"] == "transcriber.paid_work_lost"]
    assert lost["job_id"] == str(job_id)
    assert lost["cost_usd"] == HALF_HOUR["deepgram"]
    assert transcriber.running_jobs == []


async def test_shutdown_does_not_wait_for_the_database(
    pool: asyncpg.Pool,
    database: CuttableDatabase,
    services: Services,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(paid_write, "FIRST_DELAY_S", 60)
    await add_key(pool, provider="deepgram")
    await add_video(pool, tmp_path)
    _after_answer(services, "deepgram", database.cut)
    stop = asyncio.Event()

    with structlog.testing.capture_logs() as logs:
        loop = asyncio.create_task(Transcriber(pool=database.pool).run_loop(stop))
        await _until(lambda: any(x["event"] == "transcriber.database_down" for x in logs))
        stop.set()
        async with asyncio.timeout(3):
            await loop

    [lost] = [line for line in logs if line["event"] == "transcriber.paid_work_lost"]
    assert lost["cost_usd"] == HALF_HOUR["deepgram"]


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError(),
        TimeoutError(),
        asyncpg.CannotConnectNowError("démarrage"),
        asyncpg.AdminShutdownError("arrêt"),
        asyncpg.InterfaceError("connection is closed"),
        asyncpg.TooManyConnectionsError("complet"),
        asyncpg.DiskFullError("disque plein"),
        asyncpg.DeadlockDetectedError("interblocage"),
    ],
)
async def test_passing_errors_are_tried_again(
    error: Exception, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paid_write, "FIRST_DELAY_S", 0)
    seen: list[bool] = []

    async def write(retry: bool) -> str:
        seen.append(retry)
        if not retry:
            raise error
        return "écrit"

    assert await paid_write.db_insist(write, job_id=UUID(int=1), cost_usd=1.0) == "écrit"
    assert seen == [False, True]


@pytest.mark.parametrize(
    "error",
    [
        asyncpg.CheckViolationError("contrainte"),
        asyncpg.exceptions._base.DataError("argument"),  # noqa: SLF001 — non exportée
        ValueError("nan"),
    ],
)
async def test_other_errors_are_raised_at_once(error: Exception) -> None:
    calls = 0

    async def write(retry: bool) -> None:
        nonlocal calls
        calls += 1
        raise error

    with pytest.raises(type(error)):
        await paid_write.db_insist(write, job_id=UUID(int=1), cost_usd=1.0)
    assert calls == 1
