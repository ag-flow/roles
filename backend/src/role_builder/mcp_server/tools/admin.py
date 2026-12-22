"""Adaptateurs MCP — `roles__cancel_request` / `roles__retry_failed` (spec §2.5)."""

from __future__ import annotations

from typing import Any

from role_builder.db import db_pool
from role_builder.mcp_server.tools.parsing import parse_item_ids
from role_builder.services.acquisition.admin import cancel_request as _cancel_request
from role_builder.services.acquisition.admin import retry_failed as _retry_failed
from role_builder.services.acquisition.errors import AcquisitionError


async def cancel_request(request_key: str, note: str | None = None) -> dict[str, Any]:
    """Annule les jobs pending/claimed ; les transcripts déjà produits restent lisibles."""
    try:
        return await _cancel_request(request_key, note, pool=db_pool.pool)
    except AcquisitionError as exc:
        return exc.to_dict()


async def retry_failed(
    request_key: str, item_ids: list[str] | None = None
) -> dict[str, Any]:
    """Re-queue les items `failed` (tous, ou une sélection explicite)."""
    try:
        return await _retry_failed(request_key, parse_item_ids(item_ids), pool=db_pool.pool)
    except AcquisitionError as exc:
        return exc.to_dict()
