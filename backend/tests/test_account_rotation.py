"""Alternance entre les comptes d'une personne, et mise de côté de ceux qui échouent."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest

from role_builder.db_helpers.account_calls import MAX_FAILURES, db_record_outcome
from role_builder.db_helpers.credentials import list_credentials
from role_builder.services import download_request, scraper_orchestrator
from tests.services.acquisition.conftest import insert_active_credential, pool  # noqa: F401
from tests.test_account_pace import _account, _channel
from tests.test_job_pace import _age, _claim
from tests.test_jobs import _discover, _read, client  # noqa: F401


async def _used(pool: asyncpg.Pool) -> UUID | None:
    job = await _claim(pool)
    assert job is not None
    return job["credentials_id"]


async def _fail(pool: asyncpg.Pool, times: int = MAX_FAILURES) -> None:
    for _ in range(times):
        job = await _claim(pool)
        assert job is not None
        await db_record_outcome(job["id"], failed=True, pool=pool)


async def test_downloads_of_a_channel_alternate_between_all_accounts(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    accounts = [await _account(pool, None, None) for _ in range(3)]
    await _channel(client, "un")
    await _discover(pool, 6)

    used = [await _used(pool) for _ in range(6)]

    assert set(used[:3]) == set(accounts)
    assert used[:3] == used[3:]


async def test_account_added_later_joins_in(client: httpx.AsyncClient, pool: asyncpg.Pool) -> None:
    first = await _account(pool, None, None)
    await _channel(client, "un")
    await _discover(pool, 4)
    assert await _used(pool) == first

    second = await _account(pool, None, None)

    assert [await _used(pool), await _used(pool)] == [second, first]


async def test_account_at_its_limit_leaves_the_others_work(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    limited = await _account(pool, 1, 60)
    free = await _account(pool, None, None)
    await _channel(client, "un")
    await _discover(pool, 5)

    used = [await _used(pool) for _ in range(4)]

    # La recherche a déjà usé le seul appel du compte limité, le premier de la liste.
    assert used == [free] * 4
    assert limited not in used
    await pool.execute("UPDATE user_credentials SET rate_limit_jobs = 1, rate_limit_period_s = 60")
    assert await _claim(pool) is None


async def test_only_active_accounts_of_the_owner_on_this_platform_serve(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    mine = await _account(pool, None, None)
    owner = await pool.fetchval("SELECT id FROM users")
    await insert_active_credential(pool, platform="youtube", user_id=uuid4())
    await insert_active_credential(pool, platform="instagram", user_id=owner)
    invalid = await _account(pool, None, None)
    await pool.execute("UPDATE user_credentials SET status = 'invalid' WHERE id = $1", invalid)
    await _channel(client, "un")
    await _discover(pool, 3)

    assert [await _used(pool) for _ in range(3)] == [mine] * 3


async def test_account_failing_in_a_row_is_set_aside_then_tried_again(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    broken = await _account(pool, None, None)
    await _channel(client, "un")
    await _discover(pool, 9)
    await _fail(pool)
    assert await _claim(pool) is None

    healthy = await _account(pool, None, None)
    assert [await _used(pool), await _used(pool)] == [healthy, healthy]

    await _age(pool, 3601)
    assert await _used(pool) == broken


async def test_success_between_failures_keeps_the_account(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _account(pool, None, None)
    await _channel(client, "un")
    await _discover(pool, 9)
    await _fail(pool, MAX_FAILURES - 1)
    job = await _claim(pool)
    assert job is not None
    await db_record_outcome(job["id"], failed=False, pool=pool)
    await _fail(pool, MAX_FAILURES - 1)

    assert await _claim(pool) is not None


async def test_pause_is_announced_and_a_relaunch_lifts_it(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    account = await _account(pool, None, None)
    await _channel(client, "un")
    await _discover(pool, 9)
    await _fail(pool)
    owner = await pool.fetchval("SELECT id FROM users")
    job_id = str(await pool.fetchval("SELECT id FROM acquisition_requests"))

    [row] = await list_credentials(user_id=owner, pool=pool)
    in_an_hour = datetime.now(UTC) + timedelta(hours=1)
    assert row["id"] == account
    assert abs(row["paused_until"] - in_an_hour) < timedelta(minutes=1)
    announced = datetime.fromisoformat((await _read(client, job_id))["next_download_at"])
    assert announced == row["paused_until"]

    await pool.execute(
        "UPDATE source_items SET status = 'failed' WHERE id = "
        "(SELECT source_item_id FROM scraping_jobs WHERE status = 'claimed' LIMIT 1)"
    )
    assert (await client.post(f"/api/jobs/{job_id}/retry")).status_code == 202

    [row] = await list_credentials(user_id=owner, pool=pool)
    assert row["paused_until"] is None
    assert await _claim(pool) is not None


async def test_next_download_follows_the_first_free_account(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _account(pool, 1, 7200)
    await _channel(client, "un")
    await _discover(pool, 3)
    await _account(pool, 1, 600)
    assert await _claim(pool) is not None
    job_id = str(await pool.fetchval("SELECT id FROM acquisition_requests"))

    announced = datetime.fromisoformat((await _read(client, job_id))["next_download_at"])

    assert timedelta(minutes=9) < announced - datetime.now(UTC) <= timedelta(minutes=10)


@pytest.mark.parametrize(
    ("returncode", "error", "failed"),
    [
        (0, None, False),
        (3, "Failed to parse JSON", True),
        (3, "[youtube] v0: Video unavailable. This content isn't available, try again later", True),
        # La plateforme a répondu : le compte n'y est pour rien.
        (3, "cette vidéo n'a pas de son", False),
        (3, "aucun audio obtenu (vidéo en direct ou indisponible)", False),
        (3, "aucune vidéo trouvée à cette adresse", False),
        (3, "ce compte Instagram est introuvable", False),
        (3, "[youtube] v0: Private video. Sign in if you've been granted access", False),
        (3, "[youtube] v0: Video unavailable. This video has been removed", False),
    ],
)
async def test_outcome_of_a_download_is_kept_for_its_account(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
    returncode: int,
    error: str | None,
    failed: bool,
) -> None:
    account = await _account(pool, None, None)
    await _channel(client, "un")
    await _discover(pool, 1)
    job = await _claim(pool)
    assert job is not None
    asked: list[dict[str, Any]] = []

    async def run_task(request: dict[str, Any]):  # noqa: ANN202
        asked.append(request)
        if error is not None:
            yield {"type": "item_failed", "item_id": "v0", "error": error}
        yield {"type": "_exit", "returncode": returncode}

    class _Store:
        async def read_secret_by_id(self, **_kwargs: Any) -> str:
            return "cookies"

    monkeypatch.setattr(download_request, "get_secret_store", _Store)
    monkeypatch.setattr(scraper_orchestrator, "run_task", run_task)
    await scraper_orchestrator.ScraperOrchestrator(pool=pool).process_one_job(job)

    assert [request["cookies_b64"] for request in asked] == ["cookies"]
    row = await pool.fetchrow(
        "SELECT credentials_id, failed FROM account_calls WHERE scraping_job_id = $1", job["id"]
    )
    assert row is not None
    assert (row["credentials_id"], row["failed"]) == (account, failed)


async def test_accounts_are_listed_newest_first_and_by_platform(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    first, second = [await _account(pool, None, None) for _ in range(2)]
    owner = await pool.fetchval("SELECT id FROM users")
    await insert_active_credential(pool, platform="youtube", user_id=uuid4())
    other = await insert_active_credential(pool, platform="tiktok", user_id=owner)

    async def ids(platform: str | None) -> list[UUID]:
        rows = await list_credentials(user_id=owner, platform=platform, pool=pool)
        return [row["id"] for row in rows]

    assert await ids(None) == [other, second, first]
    assert await ids("youtube") == [second, first]


async def test_video_names_the_account_that_downloaded_it(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    accounts = [await _account(pool, None, None) for _ in range(2)]
    await _channel(client, "un")
    await _discover(pool, 1)
    job_id = str(await pool.fetchval("SELECT id FROM acquisition_requests"))

    async def shown() -> str | None:
        return (await _read(client, job_id))["videos"][0]["account_id"]

    assert await shown() is None
    first = await _claim(pool)
    assert first is not None
    await pool.execute("UPDATE scraping_jobs SET status = 'processing' WHERE id = $1", first["id"])
    assert await shown() == str(first["credentials_id"])

    # Remise en file : le compte de l'essai précédent ne dit rien du prochain.
    await pool.execute("UPDATE scraping_jobs SET status = 'pending' WHERE id = $1", first["id"])
    assert await shown() is None
    assert (await client.post(f"/api/jobs/{job_id}/cancel")).status_code == 200
    assert await shown() is None
    assert (await client.post(f"/api/jobs/{job_id}/resume")).status_code == 202
    second = await _claim(pool)
    assert second is not None
    assert {first["credentials_id"], second["credentials_id"]} == set(accounts)
    await pool.execute("UPDATE source_items SET status = 'transcribed'")
    assert await shown() == str(second["credentials_id"])

    # Révoqué : plus de nom à montrer, et surtout pas celui de l'essai précédent.
    await pool.execute("DELETE FROM user_credentials WHERE id = $1", second["credentials_id"])
    assert await shown() is None


async def test_errors_of_an_account_stay_counted_after_a_relaunch(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    account = await _account(pool, None, None)
    await _channel(client, "un")
    await _discover(pool, 9)
    await _fail(pool)
    job = await pool.fetchrow("SELECT id, user_id FROM acquisition_requests")
    assert job is not None

    async def counts() -> tuple[int, int, bool]:
        [row] = await list_credentials(user_id=job["user_id"], pool=pool)
        assert row["id"] == account
        return row["failed_count"], row["calls_count"], row["paused_until"] is not None

    # La recherche des vidéos est aussi un appel.
    assert await counts() == (3, 4, True)

    await pool.execute(
        "UPDATE source_items SET status = 'failed' WHERE id = "
        "(SELECT source_item_id FROM scraping_jobs WHERE status = 'claimed' LIMIT 1)"
    )
    assert (await client.post(f"/api/jobs/{job['id']}/retry")).status_code == 202
    assert await counts() == (3, 4, False)

    # Oubliés pour la mise de côté : il en faut trois nouveaux.
    await _fail(pool, MAX_FAILURES - 1)
    assert await counts() == (5, 6, False)
    await _fail(pool, 1)
    assert await counts() == (6, 7, True)
