"""Durées de conservation des audios et des textes, pour tout le serveur.

- GET /api/retention → lisible par toute personne connectée
- PUT /api/retention → admin seulement
"""

from __future__ import annotations

from typing import Annotated

import structlog
from fastapi import APIRouter, Depends

from role_builder.auth.dependencies import CurrentUser, get_admin, get_current_user
from role_builder.config import settings
from role_builder.db import db_pool
from role_builder.db_helpers.instance_settings import db_save_retention
from role_builder.schemas.retention import Retention, RetentionOut
from role_builder.services.retention_settings import apply_saved_retention

router = APIRouter()
log = structlog.get_logger(__name__)


def _current(user: CurrentUser) -> RetentionOut:
    return RetentionOut(
        audio_done_retention_h=settings.audio_done_retention_h,
        audio_orphan_retention_h=settings.audio_orphan_retention_h,
        result_retention_days=settings.result_retention_days,
        can_edit=user.is_admin,
    )


@router.get("/retention")
async def read(user: Annotated[CurrentUser, Depends(get_current_user)]) -> RetentionOut:
    """Durées en vigueur."""
    return _current(user)


@router.put("/retention")
async def save(request: Retention, user: Annotated[CurrentUser, Depends(get_admin)]) -> RetentionOut:
    """Enregistre les durées ; elles valent aussitôt."""
    await db_save_retention(**request.model_dump(), updated_by=user.user_id, pool=db_pool.pool)
    await apply_saved_retention(pool=db_pool.pool)
    log.info("retention.changed", user_id=str(user.user_id), **request.model_dump())
    return _current(user)
