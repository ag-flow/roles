"""Une partition impossible à créer au démarrage ne doit pas empêcher de servir."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient


def test_backend_starts_when_partitions_cannot_be_created(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from role_builder import main

    calls: list[dict[str, Any]] = []

    async def no_migration(_dir: Path, **_: Any) -> list[str]:
        return []

    async def no_prune(_value: str, **_: Any) -> None:
        return None

    async def failing_partitions(**kwargs: Any) -> int:
        calls.append(kwargs)
        raise asyncpg.CheckViolationError("la partition par défaut contient déjà ce jour")

    monkeypatch.setattr(main.settings, "disable_migrations", False)
    monkeypatch.setattr(main, "run_migrations", no_migration)
    monkeypatch.setattr(main, "apply_prune", no_prune)
    monkeypatch.setattr(main, "ensure_partitions", failing_partitions)

    with client:
        assert client.get("/health/").status_code == 200

    assert len(calls) == 1
