"""Tests de store_with_retry — une transcription payée survit à une coupure de la base."""
from __future__ import annotations

from typing import Any
from uuid import uuid4

import asyncpg
import pytest

from worker import store_retry


def _patch_store(monkeypatch: pytest.MonkeyPatch, outcomes: list[Exception | bool]) -> None:
    async def scripted_store(*_: Any, **__: Any) -> bool:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(store_retry, "store_result", scripted_store)
    monkeypatch.setattr(store_retry, "_STORE_RETRY_DELAYS_S", (0.0, 0.0))


async def test_result_is_stored_once_the_database_is_back(monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes: list[Exception | bool] = [
        ConnectionRefusedError(),
        asyncpg.CannotConnectNowError("the database system is starting up"),
        True,
    ]
    _patch_store(monkeypatch, outcomes)

    assert await store_retry.store_with_retry(uuid4()) is True
    assert outcomes == []


async def test_lasting_outage_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_store(monkeypatch, [ConnectionRefusedError() for _ in range(3)])

    with pytest.raises(ConnectionRefusedError):
        await store_retry.store_with_retry(uuid4())


async def test_rejected_data_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes: list[Exception | bool] = [asyncpg.CheckViolationError("refus"), True]
    _patch_store(monkeypatch, outcomes)

    with pytest.raises(asyncpg.CheckViolationError):
        await store_retry.store_with_retry(uuid4())

    assert outcomes == [True]


async def test_cancelled_job_is_reported_without_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes: list[Exception | bool] = [False, True]
    _patch_store(monkeypatch, outcomes)

    assert await store_retry.store_with_retry(uuid4()) is False
    assert outcomes == [True]
