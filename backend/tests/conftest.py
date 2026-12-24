"""Shared pytest fixtures."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest
import structlog
from fastapi.testclient import TestClient

# Stub env vars set at import time so that modules instantiating Settings()
# at module load (e.g. role_builder.config) do not fail during test collection.
os.environ.setdefault("DATABASE_URL", "postgresql://stub")


class _StubConn:
    async def fetchval(self, query: str) -> int:
        assert query == "SELECT 1"
        return 1


class _StubAcquireCtx:
    async def __aenter__(self) -> _StubConn:
        return _StubConn()

    async def __aexit__(self, *args: Any) -> None:
        return None


class _StubPool:
    def acquire(self) -> _StubAcquireCtx:
        return _StubAcquireCtx()

    async def close(self) -> None:
        return None


@pytest.fixture(scope="session", autouse=True)
def uncached_loggers() -> Iterator[None]:
    """Empêche les journaux de se figer sur la configuration d'un autre test.

    Chaque démarrage de l'application reconfigure structlog : un journal mis en
    cache avant échapperait ensuite à `capture_logs`, selon l'ordre des tests.
    """
    configure = structlog.configure
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            structlog,
            "configure",
            lambda **options: configure(**{**options, "cache_logger_on_first_use": False}),
        )
        yield


@pytest.fixture()
def stubbed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set the minimal env vars required by Settings."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://stub")


async def _no_saved_retention(**_: object) -> None:
    """Sans base : rien d'enregistré à l'écran."""


@pytest.fixture()
def client(stubbed_env: None, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """FastAPI TestClient with a stubbed DB pool and orchestrator disabled."""
    from cryptography.fernet import Fernet

    from role_builder import db as db_module
    from role_builder.config import settings as _settings
    from role_builder.main import app

    monkeypatch.setattr(
        _settings, "secret_encryption_key", Fernet.generate_key().decode(), raising=False
    )

    monkeypatch.setattr(_settings, "disable_orchestrator", True, raising=False)
    monkeypatch.setattr(_settings, "disable_ws_relay", True, raising=False)
    monkeypatch.setattr(_settings, "disable_worker_manager", True, raising=False)
    monkeypatch.setattr(_settings, "disable_scheduler", True, raising=False)
    monkeypatch.setattr(_settings, "disable_transcriber", True, raising=False)
    monkeypatch.setattr(_settings, "disable_auth", True, raising=False)
    # Les comptes locaux exigent une vraie base (cf. test_accounts_*) : un test
    # qui réactive l'authentification ici éprouve le seul mode Keycloak.
    monkeypatch.setattr(_settings, "auth_local_enabled", False, raising=False)
    monkeypatch.setattr(_settings, "disable_migrations", True, raising=False)
    monkeypatch.setattr(_settings, "disable_mcp_server", True, raising=False)
    monkeypatch.setattr("role_builder.main.apply_saved_retention", _no_saved_retention)
    monkeypatch.setattr(db_module.db_pool, "_pool", _StubPool(), raising=False)
    return TestClient(app)
