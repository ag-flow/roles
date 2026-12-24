"""CRUD asyncpg pour `transcription_jobs` (cf. migration 0005).

Helpers Sprint 3 :
- insert_job : enqueue un job avec worker_pool_id (user_<uuid> ou shared_default)
- reassign_pending_to_shared : bascule worker_pool_id user_X -> shared_default
  pour les jobs encore pending (utilisé par credit_basculer sur exhausted)
- list_jobs : monitoring / debug, filtres optionnels status + worker_pool_id

Le worker côté container claim ses jobs via un SELECT FOR UPDATE SKIP LOCKED
filtré sur son worker_pool_id (cf. docker/transcription-worker/).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg

_INSERT_SQL = """
    INSERT INTO transcription_jobs
        (source_item_id, tenant_id, audio_path, language,
         worker_pool_id, status, priority)
    SELECT $1::uuid, $2::uuid, $3::text, $4::text, $5::text, 'pending', $6::integer
    WHERE NOT EXISTS (
        SELECT 1 FROM transcription_jobs
        WHERE source_item_id = $1::uuid AND status IN ('pending', 'claimed', 'done')
    )
    RETURNING id
"""


async def insert_job(
    *,
    source_item_id: UUID,
    tenant_id: UUID,
    audio_path: str,
    language: str | None = None,
    worker_pool_id: str,
    priority: int = 0,
    pool: asyncpg.Pool,
) -> UUID | None:
    """Insère un job en attente ; None si la vidéo en a déjà un, en cours ou réussi.

    Un téléchargement interrompu après coup est rejoué : un second job ferait
    payer la transcription deux fois.
    """
    async with pool.acquire() as conn:
        new_id = await conn.fetchval(
            _INSERT_SQL,
            source_item_id,
            tenant_id,
            audio_path,
            language,
            worker_pool_id,
            priority,
        )
    return new_id  # type: ignore[no-any-return]


async def db_align_item_with_job(source_item_id: UUID, *, pool: asyncpg.Pool) -> None:
    """Rend à la vidéo l'état de son job, qu'un téléchargement rejoué a pu masquer."""
    await pool.execute(
        """
        UPDATE source_items i
        SET status = CASE j.status WHEN 'done' THEN 'transcribed'
                                   WHEN 'claimed' THEN 'transcribing'
                                   ELSE 'queued_transcription' END,
            error = NULL, updated_at = now()
        FROM transcription_jobs j
        WHERE i.id = $1 AND j.source_item_id = i.id
          AND j.status IN ('pending', 'claimed', 'done')
        """,
        source_item_id,
    )


async def has_job_for_item(source_item_id: UUID, *, pool: asyncpg.Pool) -> bool:
    """True si un transcription_job existe déjà pour cet item (hors annulés).

    Garde d'idempotence de l'entrée en pipeline : après une reprise crash, la
    ré-extraction ne doit pas insérer un second job (double transcription).
    """
    query = """
        SELECT 1 FROM transcription_jobs
        WHERE source_item_id = $1 AND status <> 'cancelled'
        LIMIT 1
    """
    async with pool.acquire() as conn:
        return await conn.fetchval(query, source_item_id) is not None


async def reassign_pending_to_shared(user_pool_id: str, *, pool: asyncpg.Pool) -> int:
    """Bascule worker_pool_id=user_X -> 'shared_default' pour tous les jobs pending.

    Retourne le nombre de lignes modifiées. Utilisé sur exhausted/invalid d'une
    primary key — les jobs en cours ne sont pas touchés (status != 'pending').
    """
    query = (
        "UPDATE transcription_jobs "
        "SET worker_pool_id = 'shared_default', updated_at = now() "
        "WHERE worker_pool_id = $1 AND status = 'pending'"
    )
    async with pool.acquire() as conn:
        status = await conn.execute(query, user_pool_id)
    # asyncpg execute() retourne 'UPDATE <n>' pour les UPDATE
    parts = status.split()
    if len(parts) >= 2 and parts[0].upper() == "UPDATE":
        try:
            return int(parts[1])
        except ValueError:
            return 0
    return 0


async def cancel_pending_claimed(source_id: UUID, *, pool: asyncpg.Pool) -> int:
    """Annule (status='cancelled') les jobs pending/claimed d'une source, via ses items.

    transcription_jobs n'a pas de source_id direct (seulement source_item_id) :
    la jointure passe par source_items. Retourne le nombre de lignes modifiées.
    """
    query = """
        UPDATE transcription_jobs
        SET status = 'cancelled', updated_at = now()
        WHERE status IN ('pending', 'claimed')
          AND source_item_id IN (SELECT id FROM source_items WHERE source_id = $1)
    """
    async with pool.acquire() as conn:
        result = await conn.execute(query, source_id)
    parts = result.split()
    if len(parts) >= 2 and parts[0].upper() == "UPDATE":
        try:
            return int(parts[1])
        except ValueError:
            return 0
    return 0


async def fail_items_with_dead_transcription_jobs(*, pool: asyncpg.Pool) -> int:
    """Marque `failed` les items bloqués en transcription dont le job a échoué.

    Le worker de transcription (container) ne fait que `mark_job_failed` sans
    toucher le `source_item` : sans réconciliation, l'item resterait
    `queued_transcription`/`transcribing` pour toujours (requête jamais
    `completed`, item invisible pour `retry_failed`). On ne bascule que si
    l'item n'a plus aucun job actif (pending/claimed/processing) — pour ne pas
    court-circuiter un retry en vol. Retourne le nombre d'items basculés.
    """
    query = """
        UPDATE source_items si
        SET status = 'failed',
            error = COALESCE(si.error, 'TRANSCRIPTION_FAILED'),
            updated_at = now()
        WHERE si.status IN ('queued_transcription', 'transcribing')
          AND EXISTS (
              SELECT 1 FROM transcription_jobs tj
              WHERE tj.source_item_id = si.id AND tj.status = 'failed'
          )
          AND NOT EXISTS (
              SELECT 1 FROM transcription_jobs tj2
              WHERE tj2.source_item_id = si.id
                AND tj2.status IN ('pending', 'claimed', 'processing')
          )
          -- En pause : la reprise relancera la transcription interrompue.
          AND NOT EXISTS (
              SELECT 1 FROM acquisition_requests r
              WHERE r.source_id = si.source_id AND r.status = 'cancelled'
          )
    """
    async with pool.acquire() as conn:
        result = await conn.execute(query)
    parts = result.split()
    if len(parts) >= 2 and parts[0].upper() == "UPDATE":
        try:
            return int(parts[1])
        except ValueError:
            return 0
    return 0


async def sum_cost_for_source(source_id: UUID, *, pool: asyncpg.Pool) -> float:
    """Somme des coûts de transcription (réel si connu, sinon estimé) d'une source."""
    query = """
        SELECT sum(COALESCE(cost_actual_usd, cost_estimate_usd, 0))
        FROM transcription_jobs
        WHERE source_item_id IN (SELECT id FROM source_items WHERE source_id = $1)
    """
    async with pool.acquire() as conn:
        total = await conn.fetchval(query, source_id)
    return float(total) if total is not None else 0.0


async def list_jobs(
    *,
    status: str | None = None,
    worker_pool_id: str | None = None,
    limit: int = 50,
    pool: asyncpg.Pool,
) -> list[dict[str, Any]]:
    """List transcription_jobs avec filtres optionnels (status + worker_pool_id)."""
    clauses: list[str] = []
    params: list[Any] = []

    if status is not None:
        params.append(status)
        clauses.append(f"status = ${len(params)}")
    if worker_pool_id is not None:
        params.append(worker_pool_id)
        clauses.append(f"worker_pool_id = ${len(params)}")

    params.append(limit)
    limit_idx = len(params)

    where = ""
    if clauses:
        where = "WHERE " + " AND ".join(clauses) + " "

    query = (
        "SELECT id, source_item_id, tenant_id, audio_path, language, "
        "worker_pool_id, status, priority, attempts, error, "
        "created_at, started_at, completed_at "
        "FROM transcription_jobs "
        f"{where}"
        f"ORDER BY created_at DESC LIMIT ${limit_idx}"
    )
    async with pool.acquire() as conn:
        rows = await conn.fetch(query, *params)
    return [dict(r) if not isinstance(r, dict) else r for r in rows]
