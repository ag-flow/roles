"""Quelles erreurs de base se réessaient quand le service distant est déjà payé."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import asyncpg
import pytest

from role_builder.services.transcription import paid_write


@pytest.fixture
def stub_pool() -> Any:
    """Assez d'un pool pour essayer une écriture qui ne touche pas la base."""
    pool = MagicMock()
    conn = MagicMock()
    conn.transaction.return_value = AsyncMock()
    pool.acquire.return_value.__aenter__.return_value = conn
    return pool


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError(),
        TimeoutError(),
        asyncpg.CannotConnectNowError("démarrage"),
        asyncpg.AdminShutdownError("arrêt"),
        asyncpg.InterfaceError("connection is closed"),
        asyncpg.TooManyConnectionsError("complet"),
        asyncpg.DiskFullError("disque plein"),
        asyncpg.DeadlockDetectedError("interblocage"),
        asyncpg.ReadOnlySQLTransactionError("lecture seule"),
        asyncpg.PostgresIOError("disque"),
        asyncpg.LockNotAvailableError("verrou"),
        asyncpg.InternalServerError("interne"),
        asyncpg.InternalClientError("protocole"),
    ],
)
async def test_passing_errors_are_tried_again(
    error: Exception, monkeypatch: pytest.MonkeyPatch, stub_pool: Any
) -> None:
    monkeypatch.setattr(paid_write, "FIRST_DELAY_S", 0)
    seen: list[bool] = []

    async def write(_: asyncpg.Connection, retry: bool) -> str:
        seen.append(retry)
        if not retry:
            raise error
        return "écrit"

    assert (
        await paid_write.db_insist(write, pool=stub_pool, job_id=UUID(int=1), cost_usd=1.0)
        == "écrit"
    )
    assert seen == [False, True]


@pytest.mark.parametrize(
    "error",
    [
        asyncpg.CheckViolationError("contrainte"),
        asyncpg.UndefinedColumnError("colonne"),
        asyncpg.exceptions._base.DataError("argument"),  # noqa: SLF001 — non exportée
        ValueError("nan"),
    ],
)
async def test_other_errors_are_raised_at_once(error: Exception, stub_pool: Any) -> None:
    calls = 0

    async def write(_: asyncpg.Connection, retry: bool) -> None:
        nonlocal calls
        calls += 1
        raise error

    with pytest.raises(type(error)):
        await paid_write.db_insist(write, pool=stub_pool, job_id=UUID(int=1), cost_usd=1.0)
    assert calls == 1
