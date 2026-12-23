"""downloader.check : verdict de l'essai réel sur les trois plateformes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from downloader import check
from downloader.models import TaskRequest


def _platforms(monkeypatch: pytest.MonkeyPatch, broken: str | None) -> list[str]:
    tried: list[str] = []

    async def fake_run(request: TaskRequest, *, audio_dir: Path) -> AsyncIterator[dict[str, Any]]:
        tried.append(request.platform)
        if request.platform == broken:
            yield {"type": "item_failed", "item_id": request.item_id, "error": "bloqué"}
        else:
            yield {"type": "item_done", "metadata": {"size_bytes": 1234}}

    monkeypatch.setattr(check.tasks, "run", fake_run)
    monkeypatch.setattr(check, "RETRY_DELAY_S", 0)
    return tried


async def test_every_platform_must_give_audio(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tried = _platforms(monkeypatch, broken=None)

    assert await check.main() == 0
    assert sorted(tried) == ["instagram", "tiktok", "youtube"]
    assert "youtube : ok" in capsys.readouterr().out


async def test_one_broken_platform_fails_after_a_second_try(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tried = _platforms(monkeypatch, broken="tiktok")

    assert await check.main() == 1
    assert tried.count("tiktok") == 2
    assert "tiktok : ÉCHEC — bloqué" in capsys.readouterr().out
