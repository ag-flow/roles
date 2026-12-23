"""Premier démarrage : le premier inscrit devient admin, rien d'autre n'est ouvert."""

from __future__ import annotations

import asyncio

import asyncpg
import pytest

from tests.accounts_helpers import FORM, PASSWORD, api, configure
from tests.services.acquisition.conftest import pool  # noqa: F401

BOOTSTRAP = "/api/auth/bootstrap"


async def test_only_registration_is_open_until_an_account_exists(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        assert (await client.get(BOOTSTRAP)).json() == {"required": True}
        assert (await client.get("/health/")).status_code == 200
        for path in ("/api/me", "/api/version", "/api/wallets", "/openapi.json", "/mcp/mcp"):
            response = await client.get(path)
            assert response.status_code == 503, path
            assert response.json() == {"detail": "first account required"}

        created = await client.post(BOOTSTRAP, json=FORM)

        assert created.status_code == 201, created.text
        assert (await client.get(BOOTSTRAP)).json() == {"required": False}
        assert (await client.get("/api/version")).status_code == 200


async def test_first_account_is_admin_and_nothing_is_stored_in_clear(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        await client.post(BOOTSTRAP, json=FORM)

    row = await pool.fetchrow("SELECT * FROM users")
    assert (row["username"], row["role"]) == ("gael", "admin")
    assert row["password_hash"].startswith("$argon2id$")
    stored = " ".join(str(value) for value in row.values()).lower()
    assert "example.org" not in stored
    assert PASSWORD not in stored


async def test_registration_closes_after_the_first_account(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        await client.post(BOOTSTRAP, json=FORM)
        second = await client.post(
            BOOTSTRAP, json={**FORM, "username": "intrus", "email": "i@example.org"}
        )

    assert second.status_code == 409
    assert await pool.fetchval("SELECT array_agg(username) FROM users") == ["gael"]


async def test_simultaneous_registrations_create_a_single_admin(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    configure(monkeypatch)
    forms = [{**FORM, "username": f"u{i}x", "email": f"{i}@example.org"} for i in range(5)]
    async with api(pool, monkeypatch) as client:
        answers = await asyncio.gather(*(client.post(BOOTSTRAP, json=f) for f in forms))

    assert sorted(a.status_code for a in answers) == [201, 409, 409, 409, 409]
    assert await pool.fetchval("SELECT count(*) FROM users") == 1


@pytest.mark.parametrize(
    "fault",
    [
        {"username": "a b"},
        {"username": "../x"},
        {"username": "x"},
        {"email": "pas-un-email"},
        {"password": "trop court"},
        {"password": "x" * 129},
        {"role": "admin"},
    ],
)
async def test_malformed_registration_is_refused(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch, fault: dict[str, str]  # noqa: F811
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        response = await client.post(BOOTSTRAP, json={**FORM, **fault})

    assert response.status_code == 422
    assert await pool.fetchval("SELECT count(*) FROM users") == 0


async def test_without_local_login_nothing_is_gated_nor_offered(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    configure(monkeypatch, auth_local_enabled=False)
    async with api(pool, monkeypatch) as client:
        assert (await client.get(BOOTSTRAP)).status_code == 404
        assert (await client.post(BOOTSTRAP, json=FORM)).status_code == 404
        assert (await client.get("/api/version")).status_code == 200


async def test_websocket_is_closed_until_an_account_exists(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    from role_builder.auth.bootstrap_gate import BootstrapGate
    from role_builder.db import db_pool

    configure(monkeypatch)
    monkeypatch.setattr(db_pool, "_pool", pool)
    sent: list[dict[str, object]] = []

    async def reached(*_: object) -> None:
        raise AssertionError("l'application ne doit pas être atteinte")

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    await BootstrapGate(reached)({"type": "websocket", "path": "/ws"}, None, send)

    assert sent == [{"type": "websocket.close", "code": 1008}]
