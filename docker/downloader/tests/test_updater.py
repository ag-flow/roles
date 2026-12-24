"""Mise à jour hebdomadaire : la version adoptée est toujours une version essayée."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from downloader import runner, updater

IMAGE = runner.YtDlp(("/image/python", "-m", "yt_dlp"), "2026.12.12")
MONDAY = datetime(2026, 12, 28, 4, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _image_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updater, "IMAGE", IMAGE)
    monkeypatch.setattr(runner, "active", IMAGE)


def _publish(monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    """Fait de `version` la dernière publiée : un vrai exécutable qui la rend."""

    async def install(folder: Path) -> None:
        python = folder / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text(f"#!/bin/sh\necho {version}\n")
        python.chmod(0o755)

    monkeypatch.setattr(updater, "_install", install)


def _platforms_answer(monkeypatch: pytest.MonkeyPatch, results: dict[str, str | None]) -> list[str]:
    """Remplace l'essai réel. Rend les versions qui l'ont subi."""
    tried: list[str] = []

    async def run() -> dict[str, str | None]:
        tried.append(runner.current().version)
        return results

    monkeypatch.setattr(updater.check, "run", run)
    return tried


async def test_newer_version_is_adopted_once_every_platform_passed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _publish(monkeypatch, "2027.01.04")
    tried = _platforms_answer(monkeypatch, {"youtube": None, "tiktok": None})

    await updater.update(tmp_path)

    assert tried == ["2027.01.04"]
    assert runner.active.version == "2027.01.04"


async def test_adopted_version_survives_a_restart(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _publish(monkeypatch, "2027.01.04")
    _platforms_answer(monkeypatch, {"youtube": None})
    await updater.update(tmp_path)
    monkeypatch.setattr(runner, "active", IMAGE)

    await updater.activate(tmp_path)

    assert runner.active.version == "2027.01.04"


async def test_one_failing_platform_keeps_the_current_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _publish(monkeypatch, "2027.01.04")
    _platforms_answer(monkeypatch, {"youtube": "bloqué", "tiktok": None})

    with pytest.raises(updater.UpdateError, match=r"2027\.01\.04.*youtube : bloqué"):
        await updater.update(tmp_path)

    assert runner.active == IMAGE
    assert runner.current() == IMAGE
    await updater.activate(tmp_path)
    assert runner.active == IMAGE
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("published", ["2026.12.12", "2026.9.30"])
async def test_version_that_is_not_newer_is_not_even_tried(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, published: str
) -> None:
    _publish(monkeypatch, published)
    tried = _platforms_answer(monkeypatch, {"youtube": None})

    await updater.update(tmp_path)

    assert tried == []
    assert runner.active == IMAGE
    assert list(tmp_path.iterdir()) == []


async def test_replaced_version_is_erased_at_the_next_update(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _platforms_answer(monkeypatch, {"youtube": None})
    for version in ("2027.01.04", "2027.01.11", "2027.01.18"):
        _publish(monkeypatch, version)
        await updater.update(tmp_path)

    # La précédente reste : un téléchargement en cours peut encore s'en servir.
    folders = [p for p in tmp_path.iterdir() if p.is_dir() and not p.is_symlink()]
    assert len(folders) == 2
    assert runner.active.version == "2027.01.18"


async def test_newer_image_wins_over_the_adopted_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _publish(monkeypatch, "2027.01.04")
    _platforms_answer(monkeypatch, {"youtube": None})
    await updater.update(tmp_path)
    newer = runner.YtDlp(IMAGE.command, "2027.2.1")
    monkeypatch.setattr(updater, "IMAGE", newer)

    await updater.activate(tmp_path)

    assert runner.active == newer


async def test_broken_adopted_version_falls_back_to_the_image(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _publish(monkeypatch, "2027.01.04")
    _platforms_answer(monkeypatch, {"youtube": None})
    await updater.update(tmp_path)
    Path(runner.active.command[0]).unlink()

    await updater.activate(tmp_path)

    assert runner.active == IMAGE


def _attempted(folder: Path, moment: datetime) -> None:
    stamp = folder / updater.STAMP
    stamp.touch()
    os.utime(stamp, (moment.timestamp(), moment.timestamp()))


def test_first_start_is_due(tmp_path: Path) -> None:
    assert updater.is_due(tmp_path, now=datetime(2026, 12, 24, tzinfo=UTC))


def test_next_attempt_waits_for_monday_morning(tmp_path: Path) -> None:
    _attempted(tmp_path, datetime(2026, 12, 24, 12, 0, tzinfo=UTC))

    assert not updater.is_due(tmp_path, now=MONDAY.replace(hour=3, minute=59))
    assert updater.is_due(tmp_path, now=MONDAY)


def test_missed_monday_is_caught_up_later_in_the_week(tmp_path: Path) -> None:
    _attempted(tmp_path, datetime(2026, 12, 24, 12, 0, tzinfo=UTC))

    assert updater.is_due(tmp_path, now=MONDAY.replace(day=30))


async def test_failed_update_is_reported_and_not_retried_the_same_week(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    async def install(_folder: Path) -> None:
        raise updater.UpdateError("installation impossible : réseau")

    monkeypatch.setattr(updater, "_install", install)

    await updater.attempt(tmp_path)

    assert "installation impossible : réseau" in capsys.readouterr().out
    assert not updater.is_due(tmp_path, now=datetime.now(UTC))


async def test_unwritable_folder_does_not_stop_the_weekly_updates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    async def install(_folder: Path) -> None:
        raise updater.UpdateError("installation impossible")

    monkeypatch.setattr(updater, "_install", install)

    await updater.attempt(tmp_path / "absent")

    assert "yt_dlp.stamp_failed" in capsys.readouterr().out
