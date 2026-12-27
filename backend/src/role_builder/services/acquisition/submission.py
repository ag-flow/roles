"""roles__submit_acquisition — soumission d'une acquisition (spec §2.1).

Crée la source + l'acquisition_request + le job de découverte, puis rend
la main immédiatement (`status=discovering`) : le pipeline scraper
existant (orchestrator + event_handlers) fait le reste, inchangé — cette
fonction ne fait que le brancher au-dessus d'une requête tracée.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

import asyncpg

from role_builder.creators import creator_from_url
from role_builder.db_helpers import credentials as credentials_helper
from role_builder.db_helpers import job_callbacks
from role_builder.db_helpers import scraping_jobs as scraping_jobs_helper
from role_builder.db_helpers import sources as sources_helper
from role_builder.services.acquisition.filters import resolve_item_filters
from role_builder.services.acquisition.platform_detection import deduce_platform, infer_source_type
from role_builder.services.acquisition.request_creation import insert_request_with_retry
from role_builder.services.acquisition.request_key import build_request_key_base


async def submit_acquisition(
    *,
    url: str,
    submitted_by: str,
    tenant_id: UUID,
    user_id: UUID | None = None,
    platform: str | None = None,
    mode: str = "discover_only",
    filters: dict[str, Any] | None = None,
    note: str | None = None,
    today: date,
    callback_target: bytes | None = None,
    pool: asyncpg.Pool,
) -> dict[str, Any]:
    """Soumet une acquisition. Retourne `{id, request_key, status, platform, url}`.

    `user_id` : propriétaire du travail, seul à le voir et à le payer.
    `callback_target` : destination chiffrée du rappel de fin de travail.

    Raises:
        AcquisitionError(INVALID_URL | UNSUPPORTED_PLATFORM)
    """
    resolved_platform = deduce_platform(url, platform_hint=platform)

    # Valide les filtres au bord : un mode=auto aux filtres invalides doit
    # échouer ici (INVALID_FILTERS) plutôt que de bloquer la requête en
    # `discovering` à l'event `discovered` (résolution auto), sans signal.
    resolve_item_filters(filters)

    credential = await credentials_helper.get_active_credential_for_platform(
        resolved_platform, user_id=user_id, pool=pool
    )
    # Sans compte, on tente en anonyme : il ne sert qu'aux vidéos restreintes.
    credentials_id = credential["id"] if credential else None

    base_key = build_request_key_base(resolved_platform, url, note=note, today=today)
    # Une seule transaction : une panne entre deux écritures laisserait un travail « en cours »
    # sans rien à exécuter, ou acquitté sans son rappel.
    async with pool.acquire() as conn, conn.transaction():
        source_id = await sources_helper.insert_source(
            tenant_id=tenant_id,
            platform=resolved_platform,
            source_type=infer_source_type(resolved_platform, url),
            url=url,
            credentials_id=credentials_id,
            creator=creator_from_url(resolved_platform, url),
            pool=conn,
        )

        job_id, request_key = await insert_request_with_retry(
            base_key,
            tenant_id=tenant_id,
            submitted_by=submitted_by,
            kind="scrape",
            source_id=source_id,
            mode=mode,
            filters=filters,
            note=note,
            status="discovering",
            user_id=user_id,
            conn=conn,
        )

        await scraping_jobs_helper.insert_job(
            source_id=source_id,
            source_item_id=None,
            tenant_id=tenant_id,
            command="discover",
            credentials_id=credentials_id,
            priority=0,
            pool=conn,
        )
        if callback_target is not None:
            await job_callbacks.db_insert_callback(
                job_id, tenant_id=tenant_id, target_encrypted=callback_target, conn=conn
            )

    return {
        "id": job_id,
        "request_key": request_key,
        "status": "discovering",
        "platform": resolved_platform,
        "url": url,
    }
