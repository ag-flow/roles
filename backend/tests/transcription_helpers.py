"""De quoi mettre en scène une transcription : services imités, clés, vidéos."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from role_builder.config import settings
from role_builder.db_helpers.transcription_keys import insert_transcription_key
from role_builder.services import secret_store
from role_builder.services.transcription import assemblyai, http
from role_builder.services.transcription.transcriber import Transcriber
from tests.fake_assemblyai import KEY, FakeAssemblyAI
from tests.fake_sync_providers import FakeDeepgram, FakeOpenAI
from tests.results_helpers import TENANT_ID

USER = UUID("00000000-0000-0000-0000-0000000000aa")


@dataclass
class Services:
    """Les services distants imités ; chacun note ce qu'il a reçu."""

    assemblyai: FakeAssemblyAI = field(default_factory=FakeAssemblyAI)
    deepgram: FakeDeepgram = field(default_factory=FakeDeepgram)
    openai: FakeOpenAI = field(default_factory=FakeOpenAI)

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        by_host = {
            "api.assemblyai.com": self.assemblyai,
            "api.deepgram.com": self.deepgram,
            "api.openai.com": self.openai,
        }
        return await by_host[request.url.host](request)


@pytest.fixture
def services(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Services:
    fakes = Services()
    monkeypatch.setattr(http, "transport", lambda: httpx.MockTransport(fakes))
    monkeypatch.setattr(assemblyai, "POLL_INTERVAL_S", 0)
    monkeypatch.setattr(settings, "secret_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "audio_volume_dir", str(tmp_path))
    monkeypatch.setattr(secret_store, "_store", None)
    return fakes


@pytest.fixture
def remote(services: Services) -> FakeAssemblyAI:
    return services.assemblyai


async def add_key(
    pool: asyncpg.Pool, *, user: UUID = USER, value: str = KEY, **fields: Any
) -> UUID:
    provider = fields.pop("provider", "assemblyai")
    secret_id = await secret_store.get_secret_store().create_secret(
        tenant_id=TENANT_ID,
        user_id=user,
        secret_type=provider,
        label="test",
        value=value,
        wallet_id=None,
        pool=pool,
    )
    return await insert_transcription_key(
        tenant_id=TENANT_ID,
        user_id=user,
        provider=provider,
        label=None,
        secret_id=secret_id,
        pool=pool,
        **fields,
    )


async def add_video(pool: asyncpg.Pool, folder: Path, *, user: UUID | None = USER) -> UUID:
    """Une vidéo dont l'audio vient d'être récupéré ; rend l'id de son job."""
    name = uuid4().hex
    audio = folder / f"{name}.mp3"
    audio.write_bytes(b"son " * 10)
    source_id = await pool.fetchval(
        "INSERT INTO sources (tenant_id, platform, source_type, url) "
        "VALUES ($1, 'youtube', 'video', 'https://youtu.be/x') RETURNING id",
        TENANT_ID,
    )
    await pool.execute(
        "INSERT INTO acquisition_requests "
        "(tenant_id, request_key, submitted_by, kind, source_id, mode, status, user_id) "
        "VALUES ($1, $2, 'gael', 'scrape', $3, 'auto', 'processing', $4)",
        TENANT_ID,
        name,
        source_id,
        user,
    )
    item_id = await pool.fetchval(
        "INSERT INTO source_items (source_id, tenant_id, platform_item_id, status) "
        "VALUES ($1, $2, $3, 'queued_transcription') RETURNING id",
        source_id,
        TENANT_ID,
        name,
    )
    return await pool.fetchval(
        "INSERT INTO transcription_jobs "
        "(source_item_id, tenant_id, audio_path, worker_pool_id, status) "
        "VALUES ($1, $2, $3, 'shared_default', 'pending') RETURNING id",
        item_id,
        TENANT_ID,
        str(audio),
    )


def files_in(folder: Path) -> list[str]:
    return [str(path) for path in folder.iterdir()]


async def work(pool: asyncpg.Pool) -> None:
    transcriber = Transcriber(pool=pool)
    await transcriber.start_ready_jobs()
    await transcriber.wait_running()


async def job_state(pool: asyncpg.Pool, job_id: UUID) -> dict[str, Any]:
    row = await pool.fetchrow(
        "SELECT j.status AS job, j.attempts, j.provider_job_id, j.next_attempt_at, "
        "i.status AS video, i.error, i.id AS item_id, j.audio_path "
        "FROM transcription_jobs j JOIN source_items i ON i.id = j.source_item_id WHERE j.id = $1",
        job_id,
    )
    assert row is not None
    return dict(row)


async def launches(pool: asyncpg.Pool) -> int:
    return await pool.fetchval("SELECT count(*) FROM transcription_launches")


async def spend(pool: asyncpg.Pool, key_id: UUID) -> float:
    return await pool.fetchval(
        "SELECT current_month_spend_usd FROM user_transcription_keys WHERE id = $1", key_id
    )
