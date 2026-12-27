"""Rappel du client à la fin d'un travail : quand, comment, et après une panne."""

# ruff: noqa: F811 — les fixtures `pool` et `client` sont importées puis reçues en paramètre.
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from structlog.testing import capture_logs

from role_builder.config import settings
from role_builder.db_helpers import job_callbacks as callbacks
from role_builder.logging_setup import configure_logging
from role_builder.services.callbacks import notifier as notifier_module
from role_builder.services.callbacks import target as target_module
from role_builder.services.callbacks.notifier import MAX_ATTEMPTS, CallbackNotifier, delay_after
from tests.callback_server import callback_server
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.test_jobs import CHANNEL, VIDEO, _discover, _read, _set, client  # noqa: F401


@pytest.fixture(autouse=True)
def encryption_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "secret_encryption_key", Fernet.generate_key().decode())


@pytest.fixture
def notifier(pool: asyncpg.Pool) -> CallbackNotifier:
    return CallbackNotifier(pool=pool)


async def _submit(client: httpx.AsyncClient, callback: dict[str, Any], url: str = VIDEO) -> str:
    response = await client.post("/api/jobs", json={"url": url, "callback": callback})
    assert response.status_code == 202, response.text
    return response.json()["id"]


async def _finished(client: httpx.AsyncClient, pool: asyncpg.Pool, callback: dict[str, Any]) -> str:
    job_id = await _submit(client, callback)
    await _discover(pool, 1)
    await _set(pool, "v0", "transcribed")
    await pool.execute("UPDATE scraping_jobs SET status = 'done'")
    return job_id


async def _row(pool: asyncpg.Pool) -> asyncpg.Record:
    return await pool.fetchrow("SELECT * FROM job_callbacks")


async def _make_due(pool: asyncpg.Pool) -> None:
    await pool.execute(
        "UPDATE job_callbacks SET next_attempt_at = now() - interval '1 second' "
        "WHERE status = 'pending'"
    )


async def test_client_is_called_once_with_an_empty_post(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier
) -> None:
    async with callback_server() as server:
        job_id = await _submit(
            client,
            {"url": f"{server.url}/fini/{{id}}?t=1", "headers": {"Authorization": "Bearer abc"}},
        )
        await _discover(pool, 1)
        await notifier.run_once()
        assert server.received == []
        assert (await _read(client, job_id))["callback"]["status"] == "waiting"

        await _set(pool, "v0", "transcribed")
        await notifier.run_once()
        await notifier.run_once()

    ((line, headers, body),) = server.received
    assert line == f"POST /fini/{job_id}?t=1 HTTP/1.1"
    assert (headers["authorization"], headers["content-length"], body) == ("Bearer abc", "0", b"")
    assert "x-roles-signature" not in headers
    assert (await _read(client, job_id))["callback"] == {
        "status": "sent",
        "attempts": 1,
        "next_attempt_at": None,
        "last_error": None,
    }
    assert (await _row(pool))["target_encrypted"] is None


async def test_signature_covers_the_date_and_the_called_url(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier
) -> None:
    async with callback_server() as server:
        job_id = await _finished(
            client, pool, {"url": f"{server.url}/{{id}}", "hmac_secret": "partagé"}
        )
        await notifier.run_once()

    headers = server.received[0][1]
    signed = f"{headers['x-roles-timestamp']}.{server.url}/{job_id}".encode()
    expected = hmac.new("partagé".encode(), signed, hashlib.sha256).hexdigest()
    assert headers["x-roles-signature"] == f"sha256={expected}"


async def test_channel_gives_one_call_when_every_video_is_over(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier
) -> None:
    async with callback_server() as server:
        await _submit(client, {"url": server.url}, CHANNEL)
        await _discover(pool, 2)
        await _set(pool, "v0", "transcribed")
        await notifier.run_once()
        assert server.received == []
        await _set(pool, "v1", "failed", "vidéo privée")
        await notifier.run_once()

    assert len(server.received) == 1


async def test_refused_link_is_an_end_too(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier
) -> None:
    async with callback_server() as server:
        await _submit(client, {"url": server.url})
        await pool.execute("UPDATE acquisition_requests SET status = 'failed'")
        await notifier.run_once()

    assert len(server.received) == 1


async def test_pause_is_not_an_end(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier
) -> None:
    async with callback_server() as server:
        job_id = await _submit(client, {"url": server.url})
        await _discover(pool, 1)
        assert (await client.post(f"/api/jobs/{job_id}/cancel")).status_code == 200
        await notifier.run_once()

    assert server.received == []
    assert (await _row(pool))["status"] == "waiting"


async def test_failure_still_being_written_is_not_an_end(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier
) -> None:
    async with callback_server() as server:
        await _submit(client, {"url": server.url})
        await _discover(pool, 1)
        await _set(pool, "v0", "failed", "x")
        await pool.execute("UPDATE scraping_jobs SET status = 'processing' WHERE command = 'download'")
        await notifier.run_once()
        assert server.received == []
        await pool.execute("UPDATE scraping_jobs SET status = 'failed'")
        await notifier.run_once()

    assert len(server.received) == 1


async def test_job_reopened_by_its_twin_waits(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    notifier: CallbackNotifier,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def twin_takes_over(*, pool: asyncpg.Pool) -> None:
        await _set(pool, "v0", "pending_download")

    monkeypatch.setattr(notifier_module, "settle_twins", twin_takes_over)
    async with callback_server() as server:
        await _submit(client, {"url": server.url})
        await _discover(pool, 1)
        await _set(pool, "v0", "failed", "x")
        await notifier.run_once()

    assert server.received == []
    assert (await _row(pool))["status"] == "waiting"


async def test_broken_twins_do_not_cancel_the_call(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    notifier: CallbackNotifier,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*, pool: asyncpg.Pool) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(notifier_module, "settle_twins", broken)
    async with callback_server() as server:
        await _finished(client, pool, {"url": server.url})
        await notifier.run_once()

    assert len(server.received) == 1


@pytest.mark.parametrize("answer", [204, 302, 404, 500])
async def test_anything_but_200_is_tried_again(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier, answer: int
) -> None:
    async with callback_server(answer) as server:
        await _finished(client, pool, {"url": server.url})
        await notifier.run_once()
        # Pas encore l'heure ; et la redirection n'est pas suivie.
        await notifier.run_once()
        assert len(server.received) == 1
        row = await _row(pool)
        assert (row["status"], row["last_error"]) == ("pending", f"réponse HTTP {answer}")
        await _make_due(pool)
        await notifier.run_once()

    assert len(server.received) == 2
    assert (await _row(pool))["status"] == "sent"


def test_delay_doubles_from_1_to_256_minutes_then_stops() -> None:
    delays = [delay_after(attempt) for attempt in range(1, MAX_ATTEMPTS + 1)]

    assert delays == [timedelta(minutes=2**n) for n in range(9)] + [None]


async def test_dead_client_is_abandoned_and_its_access_erased(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier
) -> None:
    async with callback_server(*[500] * 20) as server:
        job_id = await _finished(client, pool, {"url": server.url})
        await notifier.run_once()
        for attempt in range(1, MAX_ATTEMPTS):
            row = await _row(pool)
            wait = row["next_attempt_at"] - row["updated_at"]
            assert (row["attempts"], wait) == (attempt, delay_after(attempt))
            await _make_due(pool)
            await notifier.run_once()
        await notifier.run_once()

    assert len(server.received) == MAX_ATTEMPTS
    assert (await _read(client, job_id))["callback"] == {
        "status": "abandoned",
        "attempts": MAX_ATTEMPTS,
        "next_attempt_at": None,
        "last_error": "réponse HTTP 500",
    }
    assert (await _row(pool))["target_encrypted"] is None


async def test_silent_client_does_not_hold_the_others(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    notifier: CallbackNotifier,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(target_module, "TIMEOUT_S", 0.3)
    async with callback_server(None) as silent, callback_server() as quick:
        await _submit(client, {"url": silent.url})
        await _submit(client, {"url": quick.url})
        await _submit(client, {"url": "http://127.0.0.1:1/"})
        await pool.execute("UPDATE acquisition_requests SET status = 'failed'")
        await notifier.run_once()

    assert len(quick.received) == 1
    errors = {row["last_error"] for row in await pool.fetch("SELECT last_error FROM job_callbacks")}
    assert errors == {None, "pas de réponse en 0 s", "appel impossible (ConnectError)"}


async def test_call_cut_by_a_crash_is_made_again(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    notifier: CallbackNotifier,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def base_absente(*_: object, **__: object) -> None:
        raise OSError("base absente")

    async with callback_server() as server:
        await _finished(client, pool, {"url": server.url})
        with monkeypatch.context() as patch:
            patch.setattr(callbacks, "db_mark_sent", base_absente)
            await notifier.run_once()
        row = await _row(pool)
        assert (row["status"], row["attempts"]) == ("pending", 1)
        # Un autre backend, après redémarrage, n'a que la base pour reprendre.
        await _make_due(pool)
        await CallbackNotifier(pool=pool).run_once()

    assert len(server.received) == 2
    assert (await _row(pool))["status"] == "sent"


async def test_last_call_cut_by_a_crash_is_abandoned(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier
) -> None:
    async with callback_server(500) as server:
        await _finished(client, pool, {"url": server.url})
        await notifier.run_once()
        await pool.execute("UPDATE job_callbacks SET attempts = $1", MAX_ATTEMPTS)
        await _make_due(pool)
        await notifier.run_once()

    assert len(server.received) == 1
    row = await _row(pool)
    assert (row["status"], row["last_error"]) == ("abandoned", "dernier essai interrompu")


async def test_job_retried_before_the_answer_waits_for_its_new_end(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier
) -> None:
    async with callback_server(500) as server:
        job_id = await _submit(client, {"url": server.url})
        await _discover(pool, 1)
        await _set(pool, "v0", "failed", "x")
        await notifier.run_once()
        assert (await client.post(f"/api/jobs/{job_id}/retry")).status_code == 202
        await _make_due(pool)
        await notifier.run_once()
        row = await _row(pool)
        assert (len(server.received), row["status"], row["attempts"]) == (1, "waiting", 0)
        await _set(pool, "v0", "transcribed")
        await notifier.run_once()

    assert len(server.received) == 2


async def test_late_answer_does_not_close_a_newer_attempt(
    client: httpx.AsyncClient, pool: asyncpg.Pool, notifier: CallbackNotifier
) -> None:
    async with callback_server(500, 500) as server:
        job_id = UUID(await _finished(client, pool, {"url": server.url}))
        await notifier.run_once()
        await _make_due(pool)
        await notifier.run_once()
    await callbacks.db_mark_sent(job_id, attempt=1, pool=pool)
    await callbacks.db_mark_failed(job_id, attempt=1, error="vieux", retry_in=None, pool=pool)

    row = await _row(pool)
    assert (row["status"], row["last_error"]) == ("pending", "réponse HTTP 500")


async def test_purged_job_takes_its_callback_away(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _submit(client, {"url": "https://client.example"})
    await pool.execute("DELETE FROM acquisition_requests")

    assert await _row(pool) is None


async def test_unreadable_target_is_an_ordinary_failure(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    notifier: CallbackNotifier,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _finished(client, pool, {"url": "https://client.example"})
    monkeypatch.setattr(settings, "secret_encryption_key", Fernet.generate_key().decode())
    await notifier.run_once()

    row = await _row(pool)
    assert (row["status"], row["attempts"]) == ("pending", 1)
    assert "illisible" in row["last_error"]


async def test_nothing_confided_by_the_client_leaks(
    client: httpx.AsyncClient,
    pool: asyncpg.Pool,
    notifier: CallbackNotifier,
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_logging("DEBUG")
    caplog.set_level(logging.DEBUG)
    async with callback_server(500) as server:
        target = {
            "url": f"{server.url}/CONFIDENTIEL",
            "headers": {"X-Jeton": "CONFIDENTIEL"},
            "hmac_secret": "CONFIDENTIEL",
        }
        with capture_logs() as logs:
            job_id = await _finished(client, pool, target)
            await notifier.run_once()
        shown = await client.get(f"/api/jobs/{job_id}")

    assert len(server.received) == 1
    assert {entry["event"] for entry in logs} >= {"job.submitted", "callbacks.refused"}
    row = str(dict(await _row(pool)))
    for place in (str(logs), caplog.text, shown.text, row):
        assert "CONFIDENTIEL" not in place


async def test_job_is_never_stored_without_its_callback(
    client: httpx.AsyncClient, pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def cut(*_: object, **__: object) -> None:
        raise OSError("coupure")

    monkeypatch.setattr(callbacks, "db_insert_callback", cut)
    with pytest.raises(OSError, match="coupure"):
        await _submit(client, {"url": "https://client.example"})

    for table in ("sources", "acquisition_requests", "scraping_jobs"):
        assert await pool.fetchval(f"SELECT count(*) FROM {table}") == 0


async def test_same_link_twice_in_a_day_gives_two_jobs(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    first = await _submit(client, {"url": "https://client.example"})
    second = await _submit(client, {"url": "https://client.example"})

    assert first != second
    assert await pool.fetchval("SELECT count(*) FROM job_callbacks") == 2


async def test_job_without_callback_says_so(client: httpx.AsyncClient, pool: asyncpg.Pool) -> None:
    job = (await client.post("/api/jobs", json={"url": VIDEO})).json()

    assert job["callback"] is None
    assert await _row(pool) is None


@pytest.mark.parametrize(
    "url", ["http://localhost:8080/x", "http://10.0.0.5", "http://service-interne/{id}", "https://é.fr"]
)
async def test_any_http_address_is_accepted(
    client: httpx.AsyncClient, pool: asyncpg.Pool, url: str
) -> None:
    await _submit(client, {"url": url})


@pytest.mark.parametrize(
    "callback",
    [
        {},
        {"url": ""},
        {"url": "client.example/x"},
        {"url": "ftp://client.example"},
        {"url": "https://"},
        {"url": "https://client.example:99999"},
        {"url": "https://client.example/\r\nX: 1"},
        {"url": "https://client.example", "inconnu": 1},
        {"url": "https://client.example", "hmac_secret": ""},
        {"url": "https://client.example", "headers": {"X-A": "1\r\nX-B: 2"}},
        {"url": "https://client.example", "headers": {"X A": "1"}},
        {"url": "https://client.example", "headers": {"": "1"}},
        {"url": "https://client.example", "headers": {"Content-Length": "5"}},
        {"url": "https://client.example", "headers": {"x-roles-signature": "faux"}},
        {"url": "https://client.example", "headers": {f"X-{n}": "1" for n in range(21)}},
    ],
)
async def test_malformed_callback_creates_nothing(
    client: httpx.AsyncClient, pool: asyncpg.Pool, callback: dict[str, Any]
) -> None:
    response = await client.post("/api/jobs", json={"url": VIDEO, "callback": callback})

    assert response.status_code == 422
    assert await pool.fetchval("SELECT count(*) FROM sources") == 0


async def test_loop_survives_an_error_and_stops(
    pool: asyncpg.Pool, notifier: CallbackNotifier, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop, passes = asyncio.Event(), 0

    async def run_once() -> None:
        nonlocal passes
        passes += 1
        if passes == 1:
            raise OSError("base absente")
        stop.set()

    monkeypatch.setattr(notifier_module, "IDLE_S", 0.01)
    monkeypatch.setattr(notifier, "run_once", run_once)
    await asyncio.wait_for(notifier.run_loop(stop), timeout=5)

    assert passes == 2


async def test_closed_callback_cannot_keep_its_target(pool: asyncpg.Pool) -> None:
    with pytest.raises(asyncpg.CheckViolationError):
        await pool.execute(
            "INSERT INTO job_callbacks (job_id, tenant_id, status, target_encrypted) "
            "VALUES ($1, $1, 'sent', 'x')",
            uuid4(),
        )
