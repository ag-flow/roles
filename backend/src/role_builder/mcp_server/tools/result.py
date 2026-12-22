"""Adaptateur MCP — `roles__get_result`."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from role_builder.config import TENANT_ID_DEFAULT
from role_builder.db import db_pool
from role_builder.services.acquisition.errors import AcquisitionError
from role_builder.services.acquisition.result import get_result as _get_result


async def get_result(item_id: str) -> dict[str, Any]:
    """État d'une vidéo (`in_progress`, `succeeded`, `failed`) et son transcript.

    `item_id` vient de `roles__list_discovered` ou de `roles__request_status`.
    La lecture est répétable jusqu'à `expires_at` ; au-delà, l'erreur est
    `RESULT_EXPIRED` et il faut soumettre à nouveau la vidéo.
    """
    try:
        parsed = UUID(item_id)
    except ValueError:
        return AcquisitionError("INVALID_ITEM_ID", f"item_id {item_id!r} is not a UUID").to_dict()
    try:
        result = await _get_result(
            parsed, tenant_id=TENANT_ID_DEFAULT, now=datetime.now(UTC), pool=db_pool.pool
        )
    except AcquisitionError as exc:
        return exc.to_dict()
    return result.model_dump(mode="json")
