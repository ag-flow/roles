"""Parcours complet à travers la façade MCP réelle, jusqu'au transcript.

Soumission, découverte, sélection, transcription, lecture : seuls le scraper et
le worker de transcription (des conteneurs) sont simulés par leurs effets en
base.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import asyncpg
import pytest

from role_builder.db import db_pool as db_pool_singleton
from role_builder.db_helpers import acquisition_requests as ar
from role_builder.db_helpers import source_items as source_items_helper
from role_builder.mcp_server.tools import admin as admin_tool
from role_builder.mcp_server.tools import discovery as discovery_tool
from role_builder.mcp_server.tools import result as result_tool
from role_builder.mcp_server.tools import status as status_tool
from role_builder.mcp_server.tools import submission as submission_tool
from role_builder.services import event_handlers
from tests.results_helpers import insert_result
from tests.services.acquisition.conftest import TENANT_ID, insert_active_credential

PIVOT = {"schema_version": "1.0", "segments": [{"id": 0, "text": "Contenu."}]}


@pytest.fixture(autouse=True)
def _wire_real_pool(pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db_pool_singleton, "_pool", pool, raising=False)


async def _submit_and_select(pool: asyncpg.Pool, *, item_count: int) -> dict[str, Any]:
    await insert_active_credential(pool, platform="youtube")
    submitted = await submission_tool.submit_acquisition(
        "https://youtube.com/@clea-ux", submitted_by="claude-web"
    )
    request_key = submitted["request_key"]
    source_id = (await ar.get_by_key(request_key, pool=pool))["source_id"]
    items = [{"id": f"vid-{i}", "title": f"Vidéo {i}"} for i in range(item_count)]
    await event_handlers.handle_scraper_event(
        {"type": "discovered", "total": item_count, "items": items},
        {"id": uuid4(), "source_id": source_id, "tenant_id": TENANT_ID},
        pool=pool,
    )
    discovered = await discovery_tool.list_discovered(request_key, limit=50)
    item_ids = [str(item["item_id"]) for item in discovered["items"]]
    await discovery_tool.select_items(request_key, item_ids=item_ids)
    return {"request_key": request_key, "source_id": source_id}


async def _transcribe(pool: asyncpg.Pool, source_id: Any, platform_item_id: str) -> str:
    """Effet en base d'une transcription réussie ; rend l'id de l'item."""
    await source_items_helper.update_source_item_status(
        source_id, platform_item_id, "transcribed", pool=pool
    )
    item = await source_items_helper.get_by_platform_id(source_id, platform_item_id, pool=pool)
    await insert_result(pool, item["id"], created_at=datetime.now(UTC), content=PIVOT)
    return str(item["id"])


async def test_request_completes_and_each_transcript_is_readable(pool: asyncpg.Pool) -> None:
    ctx = await _submit_and_select(pool, item_count=2)

    first = await _transcribe(pool, ctx["source_id"], "vid-0")
    assert (await status_tool.request_status(ctx["request_key"]))["status"] == "acquiring"

    second = await _transcribe(pool, ctx["source_id"], "vid-1")
    assert (await status_tool.request_status(ctx["request_key"]))["status"] == "completed"

    for item_id in (first, second):
        payload = await result_tool.get_result(item_id)
        assert (payload["status"], payload["result"]) == ("succeeded", PIVOT)


async def test_failed_item_is_recovered_by_retry(pool: asyncpg.Pool) -> None:
    ctx = await _submit_and_select(pool, item_count=1)
    await pool.execute("UPDATE scraping_jobs SET status = 'failed'")
    await source_items_helper.update_source_item_status(
        ctx["source_id"], "vid-0", "failed", error="passerelle injoignable", pool=pool
    )
    status = await status_tool.request_status(ctx["request_key"])
    assert status["status"] == "partially_failed"

    assert await admin_tool.retry_failed(ctx["request_key"]) == {"retried_count": 1}
    item_id = await _transcribe(pool, ctx["source_id"], "vid-0")

    assert (await status_tool.request_status(ctx["request_key"]))["status"] == "completed"
    assert (await result_tool.get_result(item_id))["status"] == "succeeded"
