"""Réglages et application partagés par les tests des comptes locaux.

Module séparé et non conftest : un helper dont un paramètre s'appelle `pool`
masquerait la fixture du même nom (cf. LESSONS.md).
"""

from __future__ import annotations

import asyncpg
import httpx
import pytest
from pydantic import SecretStr

PASSWORD = "une phrase de passe"
FORM = {"username": "gael", "email": "Gael@Example.org", "password": PASSWORD}


def configure(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> None:
    from role_builder.config import settings

    values: dict[str, object] = {
        "disable_auth": False,
        "auth_local_enabled": True,
        "local_admin_secret": "x" * 32,
        "local_admin_token_ttl_s": 3600,
        "email_hash_key": SecretStr("k" * 64),
        **overrides,
    }
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)


def api(pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch) -> httpx.AsyncClient:
    """L'application réelle sur la base de test, sans son lifespan."""
    from role_builder.db import db_pool
    from role_builder.main import app

    monkeypatch.setattr(db_pool, "_pool", pool)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
