"""Connexion locale : mot de passe, jeton, et fin de validité du jeton."""

from __future__ import annotations

import time
from uuid import uuid4

import asyncpg
import jwt
import pytest

from tests.accounts_helpers import FORM, PASSWORD, api, configure
from tests.services.acquisition.conftest import pool  # noqa: F401

LOGIN = "/api/auth/local-login"


async def _register(client: object) -> str:
    response = await client.post("/api/auth/bootstrap", json=FORM)  # type: ignore[attr-defined]
    return response.json()["access_token"]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_login_opens_the_account(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        await _register(client)

        # La casse de l'identifiant ne distingue pas deux personnes.
        login = await client.post(LOGIN, json={"username": "GAEL", "password": PASSWORD})

        assert login.status_code == 200, login.text
        assert login.json()["expires_in"] == 3600
        me = await client.get("/api/me", headers=_bearer(login.json()["access_token"]))
        assert me.json()["username"] == "gael"


@pytest.mark.parametrize(("username", "password"), [("gael", "mauvais"), ("autre", PASSWORD)])
async def test_wrong_credentials_give_the_same_answer(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch, username: str, password: str  # noqa: F811
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        await _register(client)
        response = await client.post(LOGIN, json={"username": username, "password": password})

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid credentials"}


async def test_login_is_absent_when_disabled(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        token = await _register(client)
        configure(monkeypatch, auth_local_enabled=False)

        login = await client.post(LOGIN, json={"username": "gael", "password": PASSWORD})
        me = await client.get("/api/me", headers=_bearer(token))

    assert login.status_code == 404
    assert me.status_code == 401


async def test_token_of_a_purged_account_does_not_open_the_next_one(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        old = await _register(client)
        await pool.execute("DELETE FROM users")
        new = await _register(client)

        assert (await client.get("/api/me", headers=_bearer(old))).status_code == 401
        assert (await client.get("/api/me", headers=_bearer(new))).status_code == 200


@pytest.mark.parametrize(
    "forged",
    [
        {"secret": "y" * 32},
        {"exp": -10},
        {"sub": str(uuid4())},
        {"sub": "pas-un-uuid"},
        {"sid": "pas-un-uuid"},
        {"sid": None},
    ],
)
async def test_forged_or_expired_token_is_refused(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch, forged: dict[str, object]  # noqa: F811
) -> None:
    configure(monkeypatch)
    async with api(pool, monkeypatch) as client:
        claims = jwt.decode(await _register(client), options={"verify_signature": False})
        secret = str(forged.pop("secret", "x" * 32))
        if "exp" in forged:
            forged["exp"] = int(time.time()) - 10
        claims = {k: v for k, v in {**claims, **forged}.items() if v is not None}
        token = jwt.encode(claims, secret, algorithm="HS256")

        response = await client.get("/api/me", headers=_bearer(token))

    assert response.status_code == 401


async def test_changing_the_case_of_the_name_does_not_reset_the_delay(
    pool: asyncpg.Pool,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from role_builder.routes import auth_local

    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    configure(monkeypatch)
    monkeypatch.setattr(auth_local, "_failed_attempts", {})
    monkeypatch.setattr(auth_local.asyncio, "sleep", sleep)
    async with api(pool, monkeypatch) as http:
        await http.post("/api/auth/bootstrap", json=FORM)
        for name in ("gael", "Gael", "GAEL", "gAel"):
            await http.post("/api/auth/local-login", json={"username": name, "password": "faux"})

    assert waited[:3] == [0.0, 0.0, 0.0]
    assert waited[3] > 0
