"""Surface HTTP : flux d'événements, refus, et arrêt quand l'appelant s'en va."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import uvicorn

from downloader import app as app_module
from downloader import tasks
from tests.test_models import VALID

Install = Callable[[str], Path]


@pytest.fixture(autouse=True)
def _audio_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "audio").mkdir()
    monkeypatch.setenv("AUDIO_VOLUME_DIR", str(tmp_path / "audio"))


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_module.app), base_url="http://test"
    )


async def test_task_answers_one_event_per_line(fake_yt_dlp: Install) -> None:
    fake_yt_dlp("out('mp3', b'son')")
    async with _client() as client:
        response = await client.post("/tasks", json=VALID)

    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[0] == {"type": "started", "task_id": "t1"}
    assert events[-1] == {"type": "_exit", "returncode": 0}


async def test_refusal_never_repeats_the_input() -> None:
    async with _client() as client:
        response = await client.post(
            "/tasks", json={**VALID, "url": "http://backend/", "cookies_b64": "valeur-secrete"}
        )

    assert response.status_code == 422
    assert "valeur-secrete" not in response.text
    assert "adresse" in response.text


async def test_health_reports_the_yt_dlp_version_in_use(fake_yt_dlp: Install) -> None:
    fake_yt_dlp("")
    async with _client() as client:
        body = (await client.get("/health")).json()

    assert body == {"status": "ok", "yt_dlp": "2020.01.01"}


async def test_health_fails_without_a_writable_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDIO_VOLUME_DIR", "/n/existe/pas")
    async with _client() as client:
        assert (await client.get("/health")).status_code == 503


async def test_download_stops_when_the_caller_leaves(
    fake_yt_dlp: Install, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sur un vrai serveur : la détection du départ dépend d'uvicorn, pas de l'ASGI de test."""
    monkeypatch.setattr(tasks, "HEARTBEAT_S", 0.05)
    beat = tmp_path / "battement"
    fake_yt_dlp(
        f"while True:\n    pathlib.Path({str(beat)!r}).write_text(str(time.time()))\n"
        "    time.sleep(0.05)\n"
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app_module.app, port=port, log_level="error"))
    serving = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 — uvicorn n'expose pas d'événement
        await asyncio.sleep(0.02)
    async with (
        httpx.AsyncClient() as client,
        client.stream("POST", f"http://127.0.0.1:{port}/tasks", json=VALID) as response,
    ):
        async for _ in response.aiter_lines():
            if beat.exists():
                break

    await asyncio.sleep(1)
    last = beat.read_text()
    await asyncio.sleep(0.5)

    assert beat.read_text() == last
    server.should_exit = True
    await serving


async def test_startup_takes_back_the_adopted_yt_dlp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    activated: list[Path] = []

    async def activate(folder: Path) -> None:
        activated.append(folder)

    monkeypatch.setattr(app_module.updater, "activate", activate)
    monkeypatch.setenv("YT_DLP_DIR", str(tmp_path))

    async with app_module.app.router.lifespan_context(app_module.app):
        assert activated == [tmp_path]


async def test_updates_are_off_without_a_folder_to_keep_them(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("YT_DLP_DIR", raising=False)

    async with app_module.app.router.lifespan_context(app_module.app):
        assert "yt_dlp.updates_disabled" in capsys.readouterr().out
