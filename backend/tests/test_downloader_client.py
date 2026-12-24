"""services.downloader_client : flux d'événements du téléchargeur et ses pannes."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from role_builder.services import downloader_client
from role_builder.services.downloader_client import (
    DownloaderError,
    DownloaderUnreachableError,
    DownloadInterruptedError,
    run_task,
)


def _serve(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    monkeypatch.setattr(downloader_client, "_transport", lambda: httpx.MockTransport(handler))


async def test_events_are_yielded_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    events = [{"type": "started"}, {"type": "_exit", "returncode": 0}]
    received: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        received["url"] = str(request.url)
        received["body"] = json.loads(request.content)
        return httpx.Response(200, text="".join(json.dumps(e) + "\n" for e in events))

    _serve(monkeypatch, handler)

    assert [e async for e in run_task({"task_id": "t"})] == events
    assert received == {"url": "http://downloader:8000/tasks", "body": {"task_id": "t"}}


async def test_refusal_gives_its_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    detail = [{"loc": ["body"], "msg": "adresse étrangère à youtube"}]
    _serve(monkeypatch, lambda _r: httpx.Response(422, json={"detail": detail}))

    with pytest.raises(DownloaderError, match="adresse étrangère à youtube"):
        [e async for e in run_task({})]


async def test_unreachable_service_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    _serve(monkeypatch, handler)

    with pytest.raises(DownloaderUnreachableError, match="injoignable"):
        [e async for e in run_task({})]


async def test_stream_cut_before_its_end_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sans `_exit`, la tâche n'est pas finie : la croire réussie perdrait la vidéo."""
    _serve(monkeypatch, lambda _r: httpx.Response(200, text='{"type": "started"}\n'))

    with pytest.raises(DownloadInterruptedError, match="interrompu"):
        [e async for e in run_task({})]


async def test_service_in_error_is_an_interruption_and_not_a_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch, lambda _r: httpx.Response(503))

    with pytest.raises(DownloadInterruptedError, match="503"):
        [e async for e in run_task({})]
