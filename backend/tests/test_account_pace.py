"""Rythme d'un compte de réseau social : ses recherches et téléchargements réunis."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest

from role_builder.db_helpers.scraping_jobs import claim_next_pending_job, requeue_job
from tests.accounts_helpers import FORM, api, configure
from tests.services.acquisition.conftest import insert_active_credential, pool  # noqa: F401
from tests.test_job_pace import _age, _claim
from tests.test_jobs import _discover, _submit, client  # noqa: F401


async def _account(pool: asyncpg.Pool, jobs: int | None, period_s: int | None) -> UUID:
    owner = await pool.fetchval("SELECT id FROM users")
    account = await insert_active_credential(pool, platform="youtube", user_id=owner)
    await pool.execute(
        "UPDATE user_credentials SET rate_limit_jobs = $2, rate_limit_period_s = $3 WHERE id = $1",
        account,
        jobs,
        period_s,
    )
    return account


async def _channel(client: httpx.AsyncClient, name: str) -> None:
    job = await _submit(client, f"https://www.youtube.com/@{name}")
    pace = {"rate_limit_jobs": None, "rate_limit_period_s": None}
    assert (await client.patch(f"/api/jobs/{job['id']}", json=pace)).status_code == 200


async def test_account_limit_covers_all_its_channels_and_searches(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _account(pool, 3, 60)
    await _channel(client, "un")
    await _discover(pool, 2)
    await _channel(client, "deux")

    # Une recherche est déjà faite : restent deux appels sur les trois.
    assert await _claim(pool) is not None
    assert await _claim(pool) is not None
    assert await _claim(pool) is None
    await _age(pool, 61)
    assert await _claim(pool) is not None


async def test_limit_of_an_account_does_not_hold_the_others(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _account(pool, 1, 60)
    await _submit(client, "https://www.youtube.com/@limitee")
    await _submit(client, "https://www.youtube.com/@attend")
    # Un travail sans compte, sur une autre plateforme.
    await _submit(client, "https://www.tiktok.com/@libre")

    claimed = [await _claim(pool), await _claim(pool)]

    assert all(claimed)
    platforms = await pool.fetch(
        "SELECT s.platform FROM scraping_jobs j JOIN sources s ON s.id = j.source_id "
        "WHERE j.status = 'claimed' ORDER BY 1"
    )
    assert [row["platform"] for row in platforms] == ["tiktok", "youtube"]
    assert await claim_next_pending_job("test", pool=pool) is None


async def test_account_without_limit_is_not_held(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _account(pool, None, None)
    for name in ("un", "deux", "trois"):
        await _submit(client, f"https://www.youtube.com/@{name}")

    assert all([await _claim(pool) for _ in range(3)])


async def test_owner_sets_and_removes_the_limit(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as http:
        token = (await http.post("/api/auth/bootstrap", json=FORM)).json()["access_token"]
        http.headers["Authorization"] = f"Bearer {token}"
        mine = await _account(pool, None, None)
        other = await insert_active_credential(pool, platform="youtube", user_id=uuid4())
        limit = {"rate_limit_jobs": 10, "rate_limit_period_s": 60}

        done = await http.patch(f"/api/credentials/{mine}", json=limit)
        assert done.status_code == 200, done.text
        assert limit.items() <= done.json().items()
        assert limit.items() <= (await http.get("/api/credentials")).json()[0].items()

        assert (await http.patch(f"/api/credentials/{other}", json=limit)).status_code == 404
        for invalid in ({}, limit | {"rate_limit_period_s": None}, limit | {"rate_limit_jobs": 0}):
            assert (await http.patch(f"/api/credentials/{mine}", json=invalid)).status_code == 422

        none = {"rate_limit_jobs": None, "rate_limit_period_s": None}
        assert none.items() <= (await http.patch(f"/api/credentials/{mine}", json=none)).json().items()
    assert await pool.fetchval("SELECT count(*) FROM user_credentials WHERE rate_limit_jobs > 0") == 0


async def test_call_counts_for_the_account_that_really_serves(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _account(pool, None, None)
    await _submit(client, "https://www.youtube.com/@un")
    # Une relance a rattaché la chaîne à un autre compte après la création du job.
    current = await _account(pool, 1, 60)
    await pool.execute("UPDATE sources SET credentials_id = $1", current)
    await _submit(client, "https://www.youtube.com/@deux")

    assert await _claim(pool) is not None
    assert await _claim(pool) is None


async def test_interrupted_call_counts_and_one_never_sent_does_not(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _account(pool, 2, 60)
    await _submit(client, "https://www.youtube.com/@un")

    for _ in range(3):
        job = await _claim(pool)
        assert job is not None
        await requeue_job(job["id"], attempted=False, pool=pool)
    for _ in range(2):
        job = await _claim(pool)
        assert job is not None
        await requeue_job(job["id"], attempted=True, pool=pool)
    # Le même job, pris deux fois : la plateforme a bien vu deux appels.
    assert await _claim(pool) is None
