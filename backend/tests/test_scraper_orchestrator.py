"""Tests for services.scraper_orchestrator — process_one_job + run_loop."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest


@pytest.fixture(autouse=True)
def _disk_guard_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """La garde disque a ses propres tests (services/test_audio_sweeper.py) ;
    laissée active, elle ferait dépendre ceux-ci du disque de la machine."""
    from role_builder.services import scraper_orchestrator

    async def fake_guard() -> None:
        return None

    monkeypatch.setattr(scraper_orchestrator, "check_disk_guard", fake_guard)


@pytest.fixture()
def calls() -> dict[str, list[Any]]:
    return {
        "mark_processing": [],
        "mark_done": [],
        "mark_failed": [],
        "get_source": [],
        "handle_event": [],
        "update_item": [],
    }


@pytest.fixture()
def patched(monkeypatch: pytest.MonkeyPatch, calls: dict[str, list[Any]]) -> Any:
    """Patch out db_helpers + downloader_client + handle_scraper_event."""
    from role_builder.db_helpers import scraping_jobs as sj
    from role_builder.db_helpers import sources as sm
    from role_builder.services import event_handlers, scraper_orchestrator

    async def fake_mark_processing(job_id: Any, **kw: Any) -> None:
        calls["mark_processing"].append(job_id)

    async def fake_mark_done(job_id: Any, **kw: Any) -> None:
        calls["mark_done"].append(job_id)

    async def fake_mark_failed(job_id: Any, error: str, **kw: Any) -> None:
        calls["mark_failed"].append((job_id, error))

    async def fake_get_source(source_id: Any, **kw: Any) -> dict[str, Any]:
        calls["get_source"].append(source_id)
        return {
            "id": source_id,
            "platform": "youtube",
            "url": "https://www.youtube.com/@example",
        }

    async def fake_build_request(job: Any, source: Any, **kw: Any) -> dict[str, Any]:
        return {"task_id": str(job["id"]), "url": source["url"]}

    async def fake_get_item(item_id: Any, **kw: Any) -> dict[str, Any]:
        return {"id": item_id, "platform_item_id": "v1"}

    async def fake_update_item(*args: Any, **kw: Any) -> None:
        calls["update_item"].append((*args, kw["error"]))

    async def fake_handle_event(event: dict[str, Any], job: dict[str, Any], **kw: Any) -> None:
        calls["handle_event"].append((event, job))

    monkeypatch.setattr(scraper_orchestrator, "build_request", fake_build_request)
    monkeypatch.setattr(scraper_orchestrator.source_items, "get_by_id", fake_get_item)
    monkeypatch.setattr(
        scraper_orchestrator.source_items, "update_source_item_status", fake_update_item
    )
    monkeypatch.setattr(sj, "mark_job_processing", fake_mark_processing)
    monkeypatch.setattr(sj, "mark_job_done", fake_mark_done)
    monkeypatch.setattr(sj, "mark_job_failed", fake_mark_failed)
    monkeypatch.setattr(sm, "get_source", fake_get_source)
    monkeypatch.setattr(event_handlers, "handle_scraper_event", fake_handle_event)
    monkeypatch.setattr(scraper_orchestrator, "handle_scraper_event", fake_handle_event)
    return calls


def _make_runner(events: list[dict[str, Any]]) -> Any:
    """Return an async generator factory yielding the given events."""

    async def runner(payload: dict[str, Any]) -> Any:
        runner.last_payload = payload  # type: ignore[attr-defined]
        for ev in events:
            yield ev

    return runner


async def test_process_one_job_discover_runs_runner_and_marks_done(
    patched: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """process_one_job builds payload, drives events through handler, marks done on rc=0."""
    from role_builder.services import scraper_orchestrator

    runner = _make_runner(
        [
            {"type": "started", "task_id": "t1"},
            {"type": "discovered", "total": 1, "items": [{"id": "v1"}]},
            {"type": "complete", "downloaded": 1},
            {"type": "_exit", "returncode": 0},
        ]
    )
    monkeypatch.setattr(scraper_orchestrator, "run_task", runner)

    job_id = uuid4()
    source_id = uuid4()
    tenant_id = uuid4()
    job = {
        "id": job_id,
        "source_id": source_id,
        "source_item_id": None,
        "tenant_id": tenant_id,
        "command": "discover",
        "credentials_id": None,
    }

    orch = scraper_orchestrator.ScraperOrchestrator(pool=object(), worker_id="w-1")
    await orch.process_one_job(job)

    # Lifecycle: marked processing once, done once, never failed
    assert patched["mark_processing"] == [job_id]
    assert patched["mark_done"] == [job_id]
    assert patched["mark_failed"] == []
    # Source fetched
    assert patched["get_source"] == [source_id]
    # Events dispatched: started, discovered, complete (the _exit may or may not be
    # forwarded — implementation choice, but must not crash)
    handler_event_types = [c[0]["type"] for c in patched["handle_event"]]
    assert "started" in handler_event_types
    assert "discovered" in handler_event_types
    assert "complete" in handler_event_types

    assert runner.last_payload == {  # type: ignore[attr-defined]
        "task_id": str(job_id),
        "url": "https://www.youtube.com/@example",
    }


async def test_process_one_job_marks_failed_on_nonzero_returncode(
    patched: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-zero returncode marks the job failed."""
    from role_builder.services import scraper_orchestrator

    runner = _make_runner(
        [
            {"type": "started", "task_id": "t2"},
            {"type": "_exit", "returncode": 2},
        ]
    )
    monkeypatch.setattr(scraper_orchestrator, "run_task", runner)

    job_id = uuid4()
    job = {
        "id": job_id,
        "source_id": uuid4(),
        "source_item_id": None,
        "tenant_id": uuid4(),
        "command": "discover",
        "credentials_id": None,
    }
    orch = scraper_orchestrator.ScraperOrchestrator(pool=object(), worker_id="w-1")
    await orch.process_one_job(job)

    assert patched["mark_done"] == []
    assert len(patched["mark_failed"]) == 1
    failed_job_id, error_msg = patched["mark_failed"][0]
    assert failed_job_id == job_id
    assert "2" in error_msg


async def test_failed_download_marks_the_video_with_its_reason(
    patched: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from role_builder.services import scraper_orchestrator

    runner = _make_runner(
        [
            {"type": "item_failed", "item_id": "v1", "error": "vidéo privée"},
            {"type": "_exit", "returncode": 3},
        ]
    )
    monkeypatch.setattr(scraper_orchestrator, "run_task", runner)
    job = _download_job()

    await scraper_orchestrator.ScraperOrchestrator(pool=object()).process_one_job(job)

    assert patched["mark_failed"] == [(job["id"], "vidéo privée")]
    assert patched["update_item"] == [(job["source_id"], "v1", "failed", "vidéo privée")]


async def test_unreachable_downloader_does_not_leave_the_video_pending(
    patched: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Restée `pending_download`, elle ne serait ni reprise ni relançable."""
    from role_builder.services import scraper_orchestrator
    from role_builder.services.downloader_client import DownloaderError

    async def broken(_payload: dict[str, Any]) -> Any:
        raise DownloaderError("téléchargeur injoignable")
        yield

    monkeypatch.setattr(scraper_orchestrator, "run_task", broken)
    job = _download_job()

    await scraper_orchestrator.ScraperOrchestrator(pool=object()).process_one_job(job)

    assert patched["mark_failed"] == [(job["id"], "téléchargeur injoignable")]
    assert patched["update_item"] == [
        (job["source_id"], "v1", "failed", "téléchargeur injoignable")
    ]


def _download_job() -> dict[str, Any]:
    return {
        "id": uuid4(),
        "source_id": uuid4(),
        "source_item_id": uuid4(),
        "tenant_id": uuid4(),
        "command": "download",
        "credentials_id": None,
    }
