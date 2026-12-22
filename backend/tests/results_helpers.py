"""Jeux de données partagés par les tests du résultat de transcription.

Module séparé et non conftest : un helper dont un paramètre s'appelle `pool`
masquerait la fixture du même nom (cf. LESSONS.md).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import asyncpg

TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")


async def seed_item(
    pool: asyncpg.Pool,
    *,
    status: str = "transcribed",
    tenant_id: UUID = TENANT_ID,
    error: str | None = None,
) -> UUID:
    """Insère une source et un item dans le statut demandé, rend l'id de l'item."""
    source_id = await pool.fetchval(
        "INSERT INTO sources (tenant_id, platform, source_type, url) "
        "VALUES ($1, 'youtube', 'video', 'https://youtube.com/watch?v=x') RETURNING id",
        tenant_id,
    )
    return await pool.fetchval(
        "INSERT INTO source_items (source_id, tenant_id, platform_item_id, status, error) "
        "VALUES ($1, $2, $3, $4, $5) RETURNING id",
        source_id,
        tenant_id,
        uuid4().hex,
        status,
        error,
    )


async def insert_result(
    pool: asyncpg.Pool,
    item_id: UUID,
    *,
    created_at: datetime,
    content: dict[str, Any] | None = None,
    tenant_id: UUID = TENANT_ID,
) -> UUID:
    """Insère un résultat daté, rend son id."""
    return await pool.fetchval(
        "INSERT INTO transcription_results "
        "(source_item_id, tenant_id, provider, content, created_at) "
        "VALUES ($1, $2, 'openai-whisper', $3::jsonb, $4) RETURNING id",
        item_id,
        tenant_id,
        json.dumps(content or {"schema_version": "1.0", "segments": []}),
        created_at,
    )
