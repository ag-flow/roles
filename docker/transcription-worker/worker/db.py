"""Helpers asyncpg du worker de transcription.

Lifecycle d'un job (cf. spec 04 § Process d'un job) :
1. claim_next_job → SELECT FOR UPDATE SKIP LOCKED + UPDATE status='claimed' (atomique)
2. store_result(content, provider_used, costs) : résultat + job + item, atomique
3. mark_job_failed(error, error_history_entry) : append jsonb + attempts+1

Workers : register_worker (idempotent ON CONFLICT) + update_worker_status.
Bascule : reassign_pending_to_shared sur épuisement de clé.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from worker.pivot import sanitize_for_jsonb

# ─── Jobs ────────────────────────────────────────────────────────────────────

_SELECT_NEXT_JOB_SQL = """
    SELECT id, source_item_id, audio_path, language,
           worker_pool_id, attempts
    FROM transcription_jobs
    WHERE status = 'pending'
      AND worker_pool_id = $1
    ORDER BY priority DESC, created_at ASC
    FOR UPDATE SKIP LOCKED
    LIMIT 1
"""

_CLAIM_JOB_SQL = """
    UPDATE transcription_jobs
    SET status = 'claimed',
        claimed_by = $1,
        claimed_at = now(),
        attempts = attempts + 1,
        updated_at = now()
    WHERE id = $2
"""


async def claim_next_job(
    worker_pool_id: str,
    worker_id: str,
    *,
    pool: asyncpg.Pool,
) -> dict[str, Any] | None:
    """Claim atomiquement le prochain job pending du pool, return None si vide."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(_SELECT_NEXT_JOB_SQL, worker_pool_id)
            if row is None:
                return None
            job = dict(row) if not isinstance(row, dict) else row
            await conn.execute(_CLAIM_JOB_SQL, worker_id, job["id"])
    return job


# Le filtre sur le statut EST la garde d'annulation : un job annulé pendant la
# transcription ne doit être ni ressuscité en `done`, ni produire de résultat.
_COMPLETE_JOB_SQL = """
    UPDATE transcription_jobs
    SET status = 'done',
        provider_used = $2,
        cost_estimate_usd = $3,
        cost_actual_usd = $4,
        completed_at = now(),
        updated_at = now()
    WHERE id = $1 AND status IN ('claimed', 'processing')
    RETURNING source_item_id, tenant_id
"""

_JOB_STATUS_SQL = "SELECT status FROM transcription_jobs WHERE id = $1"

_INSERT_RESULT_SQL = """
    INSERT INTO transcription_results (source_item_id, tenant_id, provider, content)
    VALUES ($1, $2, $3, $4::jsonb)
"""

_MARK_ITEM_TRANSCRIBED_SQL = """
    UPDATE source_items
    SET status = 'transcribed', error = NULL, updated_at = now()
    WHERE id = $1
"""


async def store_result(
    job_id: UUID,
    *,
    content: dict[str, Any],
    provider_used: str,
    cost_estimate_usd: float,
    cost_actual_usd: float | None,
    pool: asyncpg.Pool,
) -> bool:
    """Écrit le transcript et clôt le job et l'item ; False si le job était annulé.

    Une seule transaction : un item `transcribed` sans résultat serait lu comme
    expiré, et un résultat sans job `done` serait retranscrit, donc repayé.
    """
    # allow_nan=False : si l'assainissement laissait passer un non-fini, échouer
    # ici nomme la cause, là où PostgreSQL parlerait de syntaxe JSON.
    payload = json.dumps(sanitize_for_jsonb(content), allow_nan=False)
    async with pool.acquire() as conn, conn.transaction():
        job = await conn.fetchrow(
            _COMPLETE_JOB_SQL, job_id, provider_used, cost_estimate_usd, cost_actual_usd
        )
        if job is None:
            # `done` : une tentative précédente a été validée mais sa réponse
            # perdue avec la connexion. Le résultat existe, ce n'est pas un refus.
            status = await conn.fetchval(_JOB_STATUS_SQL, job_id)
            return status == "done"
        await conn.execute(
            _INSERT_RESULT_SQL, job["source_item_id"], job["tenant_id"], provider_used, payload
        )
        await conn.execute(_MARK_ITEM_TRANSCRIBED_SQL, job["source_item_id"])
    return True


# Même garde d'annulation que _COMPLETE_JOB_SQL : un échec survenu après
# l'annulation ferait passer pour une panne ce que l'utilisateur a arrêté.
_MARK_JOB_FAILED_SQL = """
    UPDATE transcription_jobs
    SET status = 'failed',
        error = $1,
        error_history = COALESCE(error_history, '[]'::jsonb) || $2::jsonb,
        attempts = attempts + 1,
        completed_at = now(),
        updated_at = now()
    WHERE id = $3 AND status IN ('claimed', 'processing')
"""


async def mark_job_failed(
    job_id: UUID,
    *,
    error: str,
    error_history_entry: dict[str, Any],
    pool: asyncpg.Pool,
) -> None:
    """Passe un job en cours à `failed` et trace l'erreur ; sans effet s'il est annulé."""
    payload = json.dumps(error_history_entry)
    async with pool.acquire() as conn:
        await conn.execute(_MARK_JOB_FAILED_SQL, error, payload, job_id)


_REASSIGN_PENDING_SQL = """
    WITH updated AS (
        UPDATE transcription_jobs
        SET worker_pool_id = 'shared_default',
            updated_at = now()
        WHERE worker_pool_id = $1
          AND status = 'pending'
        RETURNING id
    )
    SELECT count(*) FROM updated
"""


async def reassign_pending_to_shared(
    user_pool_id: str,
    *,
    pool: asyncpg.Pool,
) -> int:
    """Bascule les jobs pending d'un pool user vers shared_default. Return le count."""
    async with pool.acquire() as conn:
        count = await conn.fetchval(_REASSIGN_PENDING_SQL, user_pool_id)
    return int(count or 0)


# ─── Workers ─────────────────────────────────────────────────────────────────

_REGISTER_WORKER_SQL = """
    INSERT INTO transcription_workers
        (worker_id, worker_pool_id, provider, status, host, started_at)
    VALUES ($1, $2, $3, $4, $5, now())
    ON CONFLICT (worker_id) DO UPDATE
    SET worker_pool_id = EXCLUDED.worker_pool_id,
        provider = EXCLUDED.provider,
        status = EXCLUDED.status,
        host = EXCLUDED.host,
        started_at = now(),
        stopped_at = NULL
"""


async def register_worker(
    worker_id: str,
    worker_pool_id: str,
    provider: str,
    *,
    status: str,
    host: str | None,
    pool: asyncpg.Pool,
) -> None:
    """Idempotent : INSERT ... ON CONFLICT pour gérer les redémarrages."""
    async with pool.acquire() as conn:
        await conn.execute(
            _REGISTER_WORKER_SQL, worker_id, worker_pool_id, provider, status, host
        )


async def update_worker_status(
    worker_id: str,
    status: str,
    *,
    last_activity_at: datetime | None = None,
    stopped_at: datetime | None = None,
    pool: asyncpg.Pool,
) -> None:
    """SET status + last_activity_at / stopped_at quand fournis."""
    sets = ["status = $1"]
    args: list[Any] = [status]
    if last_activity_at is not None:
        args.append(last_activity_at)
        sets.append(f"last_activity_at = ${len(args)}")
    if stopped_at is not None:
        args.append(stopped_at)
        sets.append(f"stopped_at = ${len(args)}")
    args.append(worker_id)
    query = (
        "UPDATE transcription_workers SET "
        + ", ".join(sets)
        + f" WHERE worker_id = ${len(args)}"
    )
    async with pool.acquire() as conn:
        await conn.execute(query, *args)
