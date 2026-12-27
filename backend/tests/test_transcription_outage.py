"""Un transcript payé survit à une coupure de la base."""

# ruff: noqa: F811 — la fixture `pool` est importée puis reçue en paramètre.
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
import structlog

from role_builder.services.transcription import openai_whisper, paid_write
from role_builder.services.transcription.errors import ProviderUnavailableError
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


@pytest.fixture
def search_over(monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """Posé quand la file a fini de chercher des vidéos.

    Elle cherche encore quand la première est déjà en route : une panne provoquée à cet
    instant tomberait, une fois sur dix, sur la recherche et non sur l'écriture visée.
    """
    over = asyncio.Event()
    search = Transcriber.start_ready_jobs

    async def tracked(self: Transcriber) -> None:
        over.clear()
        await search(self)
        over.set()

    monkeypatch.setattr(Transcriber, "start_ready_jobs", tracked)
    return over


def _after_answer(
    services: Services, provider: str, search_over: asyncio.Event, then: Callable[[], None]
) -> None:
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
            await search_over.wait()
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
    search_over: asyncio.Event,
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
    _after_answer(services, provider, search_over, database.cut)
    transcriber = await _start(database)
    await _until(lambda: database.refused >= 3)
    # Pendant la coupure, le job reste à cette tâche, et l'audio sur le disque.
    assert transcriber.running_jobs == [job_id]
    assert len(files_in(tmp_path)) == 1

    database.restore()
    # Une connexion inactive pendant la coupure peut être rendue morte par le pool. En service,
    # `run_loop` recommence ; ici, la recherche ne passe qu'une fois.
    await database.pool.expire_connections()
    await transcriber.start_ready_jobs()
    await transcriber.wait_running()

    state = await job_state(pool, job_id)
    assert (state["job"], state["video"], state["attempts"]) == ("done", "transcribed", 0)
    assert await pool.fetchval("SELECT count(*) FROM transcription_results") == 1
    assert len(sent) == 1
    assert await spend(pool, key_id) == pytest.approx(HALF_HOUR[provider])
    assert await launches(pool) == 1


@pytest.mark.parametrize("silent", [False, True])
@pytest.mark.parametrize("rank", [1, 2])
@pytest.mark.parametrize("provider", ["deepgram", "assemblyai"])
async def test_answer_lost_after_the_commit_is_not_counted_twice(
    pool: asyncpg.Pool,
    database: CuttableDatabase,
    search_over: asyncio.Event,
    services: Services,
    tmp_path: Path,
    provider: str,
    rank: int,
    silent: bool,
) -> None:
    """La base valide puis tombe : vu d'ici, impossible de le distinguer d'un échec.

    Premier commit : l'envoi compté dans le rythme. Second : le texte, ou l'échec et son coût.
    """
    if silent and provider == "assemblyai":
        pytest.skip("AssemblyAI ne facture pas une vidéo sans parole")
    key_id = await add_key(pool, provider=provider)
    job_id = await add_video(pool, tmp_path)
    if silent:
        services.deepgram.utterances = []
    _after_answer(services, provider, search_over, lambda: database.lose_answer_of_commit(rank))

    with structlog.testing.capture_logs() as logs:
        await work(database.pool)

    assert [line["event"] for line in logs].count("transcriber.database_down") == (
        0 if rank == 1 and provider == "deepgram" else 1
    )
    assert (await job_state(pool, job_id))["job"] == ("failed" if silent else "done")
    assert await spend(pool, key_id) == pytest.approx(HALF_HOUR[provider])
    assert await launches(pool) == 1
    assert await pool.fetchval("SELECT count(*) FROM transcription_results") == int(not silent)


async def test_connection_gone_silent_is_replaced(
    pool: asyncpg.Pool,
    database: CuttableDatabase,
    search_over: asyncio.Event,
    services: Services,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(paid_write, "ATTEMPT_S", 0.3)
    key_id = await add_key(pool, provider="deepgram")
    job_id = await add_video(pool, tmp_path)
    _after_answer(services, "deepgram", search_over, database.freeze)

    async with asyncio.timeout(10):
        await work(database.pool)

    assert (await job_state(pool, job_id))["job"] == "done"
    assert await spend(pool, key_id) == pytest.approx(HALF_HOUR["deepgram"])
    assert await launches(pool) == 1


async def test_partly_paid_audio_is_counted_once_when_put_back(
    pool: asyncpg.Pool,
    database: CuttableDatabase,
    search_over: asyncio.Event,
    tmp_path: Path,
    services: Services,
) -> None:
    """OpenAI facture chaque morceau : le deuxième en panne, le premier reste dû."""
    key_id = await add_key(pool, provider="openai-whisper")
    job_id = await add_video(pool, tmp_path)

    async def half(*_: Any, on_started: Callable[[None], Awaitable[None]], **__: Any) -> None:
        await on_started(None)
        await search_over.wait()
        database.lose_answer_of_commit(1)
        error = ProviderUnavailableError("OpenAI indisponible")
        error.billed_usd = 0.18
        raise error

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(openai_whisper, "transcribe", half)
        await work(database.pool)

    state = await job_state(pool, job_id)
    assert (state["job"], state["attempts"]) == ("pending", 1)
    assert await spend(pool, key_id) == pytest.approx(0.18)


async def test_refused_text_that_can_be_read_again_is_not_given_up(
    pool: asyncpg.Pool, database: CuttableDatabase, services: Services, tmp_path: Path
) -> None:
    """AssemblyAI garde le texte : le relire ne coûte rien."""
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    await pool.execute(
        "ALTER TABLE transcription_results ADD CONSTRAINT jamais CHECK (provider = '')"
    )
    await work(database.pool)
    assert (await job_state(pool, job_id))["job"] == "pending"

    await pool.execute("ALTER TABLE transcription_results DROP CONSTRAINT jamais")
    await pool.execute("UPDATE transcription_jobs SET next_attempt_at = NULL")
    await work(database.pool)

    assert (await job_state(pool, job_id))["job"] == "done"
    assert len(services.assemblyai.requests) == 1


async def test_silent_video_paid_during_an_outage_is_not_sent_again(
    pool: asyncpg.Pool,
    database: CuttableDatabase,
    search_over: asyncio.Event,
    services: Services,
    tmp_path: Path,
) -> None:
    key_id = await add_key(pool, provider="deepgram")
    job_id = await add_video(pool, tmp_path)
    deepgram = services.deepgram
    deepgram.utterances = []
    _after_answer(services, "deepgram", search_over, database.cut)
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
    search_over: asyncio.Event,
    services: Services,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(paid_write, "GIVE_UP_S", 0.3)
    await add_key(pool, provider="deepgram")
    job_id = await add_video(pool, tmp_path)
    _after_answer(services, "deepgram", search_over, database.cut)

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
    search_over: asyncio.Event,
    services: Services,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(paid_write, "FIRST_DELAY_S", 60)
    await add_key(pool, provider="deepgram")
    await add_video(pool, tmp_path)
    _after_answer(services, "deepgram", search_over, database.cut)
    stop = asyncio.Event()

    with structlog.testing.capture_logs() as logs:
        loop = asyncio.create_task(Transcriber(pool=database.pool).run_loop(stop))
        await _until(lambda: any(x["event"] == "transcriber.database_down" for x in logs))
        stop.set()
        async with asyncio.timeout(3):
            await loop

    [lost] = [line for line in logs if line["event"] == "transcriber.paid_work_lost"]
    assert lost["cost_usd"] == HALF_HOUR["deepgram"]
