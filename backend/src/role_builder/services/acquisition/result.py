"""Lecture du résultat d'une vidéo par son id (cadrage V3, décision 7).

Lecture simple et répétable : aucun flag de consommation, la donnée est
disponible le temps de la rétention et pas une seconde de plus.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

import asyncpg

from role_builder.config import settings
from role_builder.db_helpers import acquisition_requests as ar
from role_builder.db_helpers import source_items as source_items_helper
from role_builder.db_helpers.transcription_results import db_get_latest_result
from role_builder.schemas.results import ItemResult
from role_builder.services.acquisition.errors import AcquisitionError
from role_builder.services.result_retention import retention_cutoff

CANCELLED = "CANCELLED"
SEARCH_FAILED = "SEARCH_FAILED"
# Requêtes dont les vidéos restantes ne seront pas traitées, et pourquoi. Une
# recherche échouée a pu laisser derrière elle les vidéos trouvées avant.
ABANDONED = {"cancelled": CANCELLED, "failed": SEARCH_FAILED}


async def get_result(
    item_id: UUID,
    *,
    tenant_id: UUID,
    user_id: UUID | None = None,
    now: datetime,
    pool: asyncpg.Pool,
) -> ItemResult:
    """Rend l'état de l'item et son transcript s'il est disponible.

    `user_id` : personne qui lit ; None lit tout.
    """
    item = await source_items_helper.get_by_id(item_id, pool=pool)
    # Même réponse pour « n'existe pas » et « appartient à un autre tenant » :
    # les distinguer révélerait l'existence de données d'autrui.
    if item is None or item["tenant_id"] != tenant_id:
        raise _unknown_item(item_id)
    request = await ar.get_by_source_id(item["source_id"], pool=pool)
    owner = request["user_id"] if request is not None else None
    if user_id is not None and owner != user_id:
        raise _unknown_item(item_id)

    status = item["status"]
    if status == "failed":
        return ItemResult(item_id=item_id, status="failed", error=item["error"])
    if status == "duplicate":
        return ItemResult(item_id=item_id, status="duplicate", duplicate_of=item["duplicate_of"])
    if status != "transcribed":
        # L'arrêt porte sur la requête et ne touche pas les items : sans ce
        # détour, l'appelant interrogerait sans fin une vidéo abandonnée.
        if request is not None and (reason := ABANDONED.get(request["status"])):
            return ItemResult(item_id=item_id, status="failed", error=reason)
        return ItemResult(item_id=item_id, status="in_progress")
    return await _resolve_available_result(item_id, tenant_id=tenant_id, now=now, pool=pool)


def _unknown_item(item_id: UUID) -> AcquisitionError:
    return AcquisitionError("UNKNOWN_ITEM", f"no item {str(item_id)!r}")


async def _resolve_available_result(
    item_id: UUID, *, tenant_id: UUID, now: datetime, pool: asyncpg.Pool
) -> ItemResult:
    # Filtre sur la rétention à la LECTURE, en plus de la purge : celle-ci ne
    # supprime que des jours entiers, une fois par nuit. Sans ce filtre, un
    # résultat expiré resterait servi jusqu'à un jour de trop.
    row = await db_get_latest_result(
        item_id, tenant_id=tenant_id, not_before=retention_cutoff(now), pool=pool
    )
    if row is None:
        raise AcquisitionError(
            "RESULT_EXPIRED",
            f"result of item {str(item_id)!r} is no longer available",
            {"retention_days": settings.result_retention_days},
        )
    return ItemResult(
        item_id=item_id,
        status="succeeded",
        result=row["content"],
        created_at=row["created_at"],
        expires_at=row["created_at"] + timedelta(days=settings.result_retention_days),
    )
