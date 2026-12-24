"""Lecture REST du résultat d'une transcription."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from role_builder.auth.dependencies import CurrentUser, get_api_caller
from role_builder.db import db_pool
from role_builder.schemas.results import ItemResult
from role_builder.services.acquisition.errors import AcquisitionError
from role_builder.services.acquisition.result import get_result

router = APIRouter()

_HTTP_STATUS_BY_CODE = {
    "UNKNOWN_ITEM": status.HTTP_404_NOT_FOUND,
    "RESULT_EXPIRED": status.HTTP_410_GONE,
}


@router.get("/results/{item_id}")
async def read_result(
    item_id: UUID,
    user: Annotated[CurrentUser, Depends(get_api_caller)],
) -> ItemResult:
    """État d'une vidéo soumise et son transcript s'il est disponible."""
    try:
        return await get_result(
            item_id,
            tenant_id=user.tenant_id,
            user_id=user.user_id,
            now=datetime.now(UTC),
            pool=db_pool.pool,
        )
    except AcquisitionError as exc:
        raise HTTPException(
            status_code=_HTTP_STATUS_BY_CODE[exc.code], detail=exc.to_dict()["error"]
        ) from exc
