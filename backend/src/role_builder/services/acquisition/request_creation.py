"""Insertion d'une acquisition_request avec unicité du request_key garantie.

`acquisition_requests.insert_request` propage `asyncpg.UniqueViolationError`
sur collision, ici levée par retry avec un suffixe aléatoire (cf.
`request_key.with_random_suffix`).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg

from role_builder.db_helpers import acquisition_requests as ar
from role_builder.services.acquisition.request_key import with_random_suffix

_MAX_KEY_ATTEMPTS = 5


async def insert_request_with_retry(
    base_key: str,
    *,
    tenant_id: UUID,
    submitted_by: str,
    kind: str,
    source_id: UUID,
    mode: str | None,
    filters: dict[str, Any] | None,
    note: str | None,
    status: str,
    user_id: UUID | None = None,
    conn: asyncpg.Connection,
) -> tuple[UUID, str]:
    """Insère l'acquisition_request et rend son id et sa clé ; nouveau suffixe sur collision."""
    candidate = base_key
    for _ in range(_MAX_KEY_ATTEMPTS):
        try:
            # Point de sauvegarde : la collision est un cas normal, et avorterait sinon toute
            # la soumission.
            async with conn.transaction():
                job_id = await ar.insert_request(
                    request_key=candidate,
                    tenant_id=tenant_id,
                    submitted_by=submitted_by,
                    kind=kind,
                    source_id=source_id,
                    mode=mode,
                    filters=filters,
                    note=note,
                    status=status,
                    user_id=user_id,
                    pool=conn,
                )
        except asyncpg.UniqueViolationError:
            candidate = with_random_suffix(base_key)
            continue
        return job_id, candidate
    raise RuntimeError(f"could not generate a unique request_key from base {base_key!r}")
