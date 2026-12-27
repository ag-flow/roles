"""Rappels à faire à la fin des travaux (`job_callbacks`)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

import asyncpg

from role_builder.db_helpers.jobs import VIDEO_COUNTS


async def db_insert_callback(
    job_id: UUID, *, tenant_id: UUID, target_encrypted: bytes, conn: asyncpg.Connection
) -> None:
    await conn.execute(
        "INSERT INTO job_callbacks (job_id, tenant_id, target_encrypted) VALUES ($1, $2, $3)",
        job_id,
        tenant_id,
        target_encrypted,
    )


async def db_list_open_callbacks(*, pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Rappels pas encore faits, avec de quoi calculer le statut de leur travail."""
    rows = await pool.fetch(
        f"""
        SELECT c.job_id, c.status AS callback_status, r.status,
               v.selected, v.transcribed, v.failed, v.duplicates, v.unsettled,
               EXISTS (SELECT 1 FROM scraping_jobs j
                        WHERE j.source_id = r.source_id
                          AND j.status IN ('claimed', 'processing')) AS in_flight
        FROM job_callbacks c
        JOIN acquisition_requests r ON r.id = c.job_id
        CROSS JOIN LATERAL ({VIDEO_COUNTS}) v
        WHERE c.status IN ('waiting', 'pending')
        """
    )
    return [dict(row) for row in rows]


async def db_mark_finished(job_ids: list[UUID], *, pool: asyncpg.Pool) -> None:
    """Le travail est terminé : son rappel est à envoyer tout de suite."""
    await pool.execute(
        """
        UPDATE job_callbacks
        SET status = 'pending', attempts = 0, next_attempt_at = now(), last_error = NULL,
            job_finished_at = now(), updated_at = now()
        WHERE job_id = ANY($1::uuid[]) AND status = 'waiting'
        """,
        job_ids,
    )


async def db_mark_reopened(job_ids: list[UUID], *, pool: asyncpg.Pool) -> None:
    """Le travail a été relancé avant que le client ne réponde : attendre sa nouvelle fin."""
    await pool.execute(
        """
        UPDATE job_callbacks
        SET status = 'waiting', attempts = 0, next_attempt_at = NULL, last_error = NULL,
            job_finished_at = NULL, updated_at = now()
        WHERE job_id = ANY($1::uuid[]) AND status = 'pending'
        """,
        job_ids,
    )


async def db_claim_due(
    *, max_attempts: int, lease: timedelta, limit: int, pool: asyncpg.Pool
) -> list[dict[str, Any]]:
    """Prend les rappels à faire maintenant et compte l'essai AVANT l'appel.

    Compté après, un essai qui arrête le backend ne le serait jamais et repartirait sans
    fin. `lease` : délai au bout duquel un essai resté sans suite est repris.
    """
    rows = await pool.fetch(
        """
        WITH due AS (
            SELECT job_id FROM job_callbacks
            WHERE status = 'pending' AND next_attempt_at <= now() AND attempts < $1
            ORDER BY next_attempt_at LIMIT $3
            FOR UPDATE SKIP LOCKED
        )
        UPDATE job_callbacks c
        SET attempts = c.attempts + 1, next_attempt_at = now() + $2::interval, updated_at = now()
        FROM due WHERE c.job_id = due.job_id
        RETURNING c.job_id, c.attempts, c.target_encrypted
        """,
        max_attempts,
        lease,
        limit,
    )
    return [dict(row) for row in rows]


# `attempts` désigne l'essai : le travail a pu être relancé, ou repris, pendant l'appel.
async def db_mark_sent(job_id: UUID, *, attempt: int, pool: asyncpg.Pool) -> None:
    await pool.execute(
        """
        UPDATE job_callbacks
        SET status = 'sent', target_encrypted = NULL, next_attempt_at = NULL, last_error = NULL,
            closed_at = now(), updated_at = now()
        WHERE job_id = $1 AND attempts = $2 AND status = 'pending'
        """,
        job_id,
        attempt,
    )


async def db_mark_failed(
    job_id: UUID, *, attempt: int, error: str, retry_in: timedelta | None, pool: asyncpg.Pool
) -> None:
    """Note l'échec ; `retry_in` à None abandonne le rappel."""
    await pool.execute(
        """
        UPDATE job_callbacks
        SET last_error = $3, updated_at = now(),
            next_attempt_at = now() + $4::interval,
            status = CASE WHEN $4::interval IS NULL THEN 'abandoned' ELSE status END,
            target_encrypted = CASE WHEN $4::interval IS NULL THEN NULL ELSE target_encrypted END,
            closed_at = CASE WHEN $4::interval IS NULL THEN now() END
        WHERE job_id = $1 AND attempts = $2 AND status = 'pending'
        """,
        job_id,
        attempt,
        error,
        retry_in,
    )


async def db_abandon_interrupted(*, max_attempts: int, error: str, pool: asyncpg.Pool) -> int:
    """Clôt les rappels dont le dernier essai a été coupé par un arrêt du backend."""
    rows = await pool.fetch(
        """
        UPDATE job_callbacks
        SET status = 'abandoned', target_encrypted = NULL, next_attempt_at = NULL,
            last_error = $2, closed_at = now(), updated_at = now()
        WHERE status = 'pending' AND attempts >= $1 AND next_attempt_at <= now()
        RETURNING job_id
        """,
        max_attempts,
        error,
    )
    return len(rows)
