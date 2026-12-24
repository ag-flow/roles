"""Clés d'API : création, portée limitée, suppression, isolation entre personnes."""

# ruff: noqa: F811 — la fixture `pool` est importée puis reçue en paramètre.
from __future__ import annotations

from uuid import uuid4

import asyncpg
import httpx
import pytest

from role_builder.auth.accounts import apply_prune
from role_builder.auth.api_keys import generate_key, hash_key
from role_builder.config import TENANT_ID_DEFAULT
from role_builder.db_helpers.api_keys import db_insert_key
from tests.accounts_helpers import FORM, api, configure
from tests.services.acquisition.conftest import pool  # noqa: F401


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _session(client: httpx.AsyncClient) -> dict[str, str]:
    response = await client.post("/api/auth/bootstrap", json=FORM)
    return _bearer(response.json()["access_token"])


async def _create(client: httpx.AsyncClient, session: dict[str, str]) -> dict[str, str]:
    response = await client.post("/api/api-keys", json={"name": " n8n "}, headers=session)
    assert response.status_code == 201, response.text
    return response.json()


async def test_key_is_shown_once_and_only_its_hash_is_stored(
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        session = await _session(client)
        created = await _create(client, session)
        listed = (await client.get("/api/api-keys", headers=session)).json()

    assert created["name"] == "n8n"
    assert created["key"].startswith(created["prefix"])
    assert [k["id"] for k in listed] == [created["id"]]
    assert "key" not in listed[0]
    stored = str(dict(await pool.fetchrow("SELECT * FROM api_keys")))
    assert created["key"] not in stored
    assert hash_key(created["key"]) in stored


async def test_key_opens_jobs_and_records_its_use(
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        session = await _session(client)
        created = await _create(client, session)
        assert created["last_used_at"] is None

        jobs = await client.get("/api/jobs", headers=_bearer(created["key"]))
        listed = (await client.get("/api/api-keys", headers=session)).json()

    assert jobs.status_code == 200
    assert listed[0]["last_used_at"] is not None


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/api-keys"),
        ("POST", "/api/api-keys"),
        ("GET", "/api/secrets"),
        ("GET", "/api/credentials"),
        ("GET", "/api/transcription-keys"),
        ("GET", "/api/wallets"),
        ("GET", "/api/me"),
    ],
)
async def test_key_opens_nothing_else(
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        created = await _create(client, await _session(client))
        response = await client.request(
            method, path, json={"name": "autre"}, headers=_bearer(created["key"])
        )

    assert response.status_code == 403


async def test_deleted_key_no_longer_works(
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        session = await _session(client)
        created = await _create(client, session)
        path = f"/api/api-keys/{created['id']}"

        assert (await client.delete(path, headers=session)).status_code == 204
        assert (await client.delete(path, headers=session)).status_code == 404
        response = await client.get("/api/jobs", headers=_bearer(created["key"]))

    assert response.status_code == 401


@pytest.mark.parametrize("headers", [{}, _bearer(generate_key()), _bearer("n'importe quoi")])
async def test_jobs_refuse_an_unknown_caller(
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
    headers: dict[str, str],
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        await _session(client)
        response = await client.get("/api/jobs", headers=headers)

    assert response.status_code == 401


async def test_keys_of_someone_else_are_invisible(
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(monkeypatch)
    other = await db_insert_key(
        tenant_id=TENANT_ID_DEFAULT,
        user_id=uuid4(),
        username="autre",
        name="la sienne",
        prefix="roles_abc",
        key_hash="h",
        pool=pool,
    )
    async with api(pool, monkeypatch) as client:
        session = await _session(client)
        listed = await client.get("/api/api-keys", headers=session)
        deleted = await client.delete(f"/api/api-keys/{other['id']}", headers=session)

    assert listed.json() == []
    assert deleted.status_code == 404
    assert await pool.fetchval("SELECT count(*) FROM api_keys") == 1


async def test_key_of_a_purged_account_does_not_open_the_next_one(
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        created = await _create(client, await _session(client))
        await apply_prune("2026-12-24", pool=pool)
        await _session(client)
        response = await client.get("/api/jobs", headers=_bearer(created["key"]))

    assert response.status_code == 401


@pytest.mark.parametrize(
    "body", [{"name": "  "}, {"name": "x" * 61}, {"name": "a\x00b"}, {"name": "a", "role": "x"}]
)
async def test_invalid_key_request_is_refused(
    pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
    body: dict[str, str],
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        response = await client.post("/api/api-keys", json=body, headers=await _session(client))

    assert response.status_code == 422
