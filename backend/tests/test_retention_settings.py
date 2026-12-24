"""Durées de conservation réglées à l'écran, et leur effet sur les audios."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import httpx
import pytest

from role_builder.config import settings
from role_builder.services.audio_sweeper import sweep_orphan_audio
from role_builder.services.retention_settings import apply_saved_retention
from tests.accounts_helpers import FORM, api, configure
from tests.fake_assemblyai import FakeAssemblyAI
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.transcription_helpers import add_key, add_video, remote, services, work  # noqa: F401

URL = "/api/retention"
CHOSEN = {
    "audio_done_retention_h": 72,
    "audio_orphan_retention_h": 12,
    "result_retention_days": 90,
}


@pytest.fixture(autouse=True)
def server_values(monkeypatch: pytest.MonkeyPatch) -> None:
    # Posées par monkeypatch pour être rendues après le test, qui les change.
    monkeypatch.setattr(settings, "audio_done_retention_h", 0)
    monkeypatch.setattr(settings, "audio_orphan_retention_h", 48)
    monkeypatch.setattr(settings, "result_retention_days", 30)
    monkeypatch.setattr(settings, "audio_min_free_gb", 0)


@pytest.fixture
async def admin(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as http:
        token = (await http.post("/api/auth/bootstrap", json=FORM)).json()["access_token"]
        http.headers["Authorization"] = f"Bearer {token}"
        yield http


async def test_saved_durations_apply_at_once_and_after_a_restart(
    admin: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    before = (await admin.get(URL)).json()
    assert (before["audio_orphan_retention_h"], before["can_edit"]) == (48, True)

    saved = await admin.put(URL, json=CHOSEN)

    assert saved.status_code == 200, saved.text
    assert (await admin.get(URL)).json() == {**CHOSEN, "can_edit": True}
    assert settings.result_retention_days == 90
    settings.result_retention_days = 30
    await apply_saved_retention(pool=pool)
    assert settings.result_retention_days == 90


async def test_server_values_hold_until_someone_chooses(pool: asyncpg.Pool) -> None:
    await apply_saved_retention(pool=pool)

    assert settings.audio_orphan_retention_h == 48


async def test_only_an_admin_changes_the_durations(
    admin: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await pool.execute("UPDATE users SET role = 'user'")

    assert (await admin.put(URL, json=CHOSEN)).status_code == 403
    assert (await admin.get(URL)).json()["can_edit"] is False
    assert await pool.fetchval("SELECT count(*) FROM instance_settings") == 0
    del admin.headers["Authorization"]
    assert (await admin.get(URL)).status_code == 401


@pytest.mark.parametrize(
    "change",
    [
        {"audio_done_retention_h": -1},
        {"audio_orphan_retention_h": 0},
        {"result_retention_days": 0},
        {"inconnu": 1},
    ],
)
async def test_invalid_durations_are_refused(
    admin: httpx.AsyncClient, change: dict[str, int]
) -> None:
    assert (await admin.put(URL, json={**CHOSEN, **change})).status_code == 422
    assert settings.result_retention_days == 30


def _audios(folder: Path) -> int:
    return len(list(folder.iterdir()))


async def test_audio_is_kept_after_its_text_for_the_chosen_time(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    settings.audio_done_retention_h = 72
    await add_key(pool)
    await add_video(pool, tmp_path)

    await work(pool)

    assert await pool.fetchval("SELECT status FROM transcription_jobs") == "done"
    done_at = await pool.fetchval("SELECT completed_at FROM transcription_jobs")
    # Au-delà des 48 h d'un audio en échec, mais en deçà des 72 h choisies.
    await sweep_orphan_audio(now=done_at + dt.timedelta(hours=71), pool=pool)
    assert _audios(tmp_path) == 1
    await sweep_orphan_audio(now=done_at + dt.timedelta(hours=73), pool=pool)
    assert _audios(tmp_path) == 0


async def test_shortened_duration_applies_to_audios_already_kept(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    settings.audio_done_retention_h = 72
    await add_key(pool)
    await add_video(pool, tmp_path)
    await work(pool)

    settings.audio_done_retention_h = 0
    await sweep_orphan_audio(now=dt.datetime.now(dt.UTC) + dt.timedelta(minutes=1), pool=pool)

    assert _audios(tmp_path) == 0


async def test_full_disk_drops_transcribed_audio_early(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    settings.audio_done_retention_h = 72
    await add_key(pool)
    await add_video(pool, tmp_path)
    await work(pool)
    await add_video(pool, tmp_path)

    settings.audio_min_free_gb = 10**9
    await sweep_orphan_audio(now=dt.datetime.now(dt.UTC) + dt.timedelta(minutes=1), pool=pool)

    # Celui qui attend encore sa transcription reste.
    assert _audios(tmp_path) == 1
    assert await pool.fetchval("SELECT count(*) FROM transcription_jobs WHERE status = 'pending'")
