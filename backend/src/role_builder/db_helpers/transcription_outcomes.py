"""Issue d'une transcription : texte, remise en attente ou échec, avec ce qu'elle a coûté.

Chaque fonction est jouée dans une transaction ouverte par l'appelant (cf. `paid_write`).
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import asyncpg

from role_builder.db_helpers.job_resume import db_close_finished_pause, db_lock_request
from role_builder.db_helpers.transcription_keys import increment_spend
from role_builder.db_helpers.transcription_results import storable


async def db_store_result(
    job_id: UUID,
    *,
    content: dict[str, Any],
    provider: str,
    cost_usd: float,
    retry: bool = False,
    conn: asyncpg.Connection,
) -> bool:
    """Écrit le transcript, clôt le job et compte la dépense ; False s'il est déjà clos.

    `retry` : un essai précédent a échoué sans qu'on sache si la base l'avait validé.
    """
    payload = json.dumps(storable(content), allow_nan=False)
    await db_lock_request(job_id, conn=conn)
    before = await conn.fetchrow(
        "SELECT status, transcription_key_id FROM transcription_jobs WHERE id = $1 FOR UPDATE",
        job_id,
    )
    # Tant que sa tâche tourne, elle seule clôt le job : « done » est donc notre essai
    # précédent, et compter de nouveau doublerait la dépense.
    if retry and before is not None and before["status"] == "done":
        return True
    if before is not None:
        await increment_spend(before["transcription_key_id"], cost_usd, conn=conn)
    # `cancelled` compris : mis en pause en cours de route, le texte est payé.
    job = await conn.fetchrow(
        "UPDATE transcription_jobs SET status = 'done', provider_used = $2, "
        "cost_estimate_usd = $3, error = NULL, completed_at = now(), updated_at = now() "
        "WHERE id = $1 AND status IN ('claimed', 'cancelled') "
        "RETURNING source_item_id, tenant_id",
        job_id,
        provider,
        cost_usd,
    )
    if job is None:
        return False
    await conn.execute(
        "INSERT INTO transcription_results (source_item_id, tenant_id, provider, content) "
        "VALUES ($1, $2, $3, $4::jsonb)",
        job["source_item_id"],
        job["tenant_id"],
        provider,
        payload,
    )
    await db_set_item_status(conn, job["source_item_id"], "transcribed")
    await db_close_finished_pause(job["source_item_id"], conn=conn)
    return True


async def db_release(
    job_id: UUID,
    *,
    error: str,
    delay_s: int,
    count_attempt: bool,
    paid_usd: float = 0.0,
    retry: bool = False,
    conn: asyncpg.Connection,
) -> None:
    """Remet un job en attente, à reprendre après `delay_s`.

    `paid_usd` : facturé sans transcript ; non compté, il échapperait au plafond mensuel.
    """
    job = await conn.fetchrow(
        "UPDATE transcription_jobs SET status = 'pending', error = $2, "
        "attempts = attempts + $3, "
        "next_attempt_at = now() + make_interval(secs => $4), "
        "updated_at = now() WHERE id = $1 AND status = 'claimed' "
        "RETURNING source_item_id, transcription_key_id",
        job_id,
        error,
        int(count_attempt),
        float(delay_s),
    )
    if job is not None:
        await db_set_item_status(conn, job["source_item_id"], "queued_transcription")
    if paid_usd:
        # Mis en pause, le job ne change pas d'état : rien ne dit si l'essai perdu avait
        # compté. Compter de trop retient des vidéos ; trop peu dépasserait le plafond.
        await _bill(conn, job_id, paid_usd, only_if="cancelled" if job is None and retry else None)


async def db_fail(
    job_id: UUID,
    *,
    error: str,
    paid_usd: float = 0.0,
    retry: bool = False,
    conn: asyncpg.Connection,
) -> None:
    """Échec définitif du job et de sa vidéo ; en pause aussi, sinon la reprise le paierait encore.

    `paid_usd` : facturé sans transcript ; non compté, il échapperait au plafond mensuel.
    """
    await db_lock_request(job_id, conn=conn)
    item_id = await conn.fetchval(
        "UPDATE transcription_jobs SET status = 'failed', error = $2, "
        "completed_at = now(), updated_at = now() "
        "WHERE id = $1 AND status IN ('claimed', 'cancelled') RETURNING source_item_id",
        job_id,
        error,
    )
    # Déjà clos au deuxième essai : le premier avait donc été validé, dépense comprise.
    if paid_usd and not (retry and item_id is None):
        await _bill(conn, job_id, paid_usd)
    if item_id is not None:
        await db_set_item_status(conn, item_id, "failed", error)
        await db_close_finished_pause(item_id, conn=conn)


async def _bill(
    conn: asyncpg.Connection, job_id: UUID, usd: float, *, only_if: str | None = None
) -> None:
    key_id = await conn.fetchval(
        "SELECT transcription_key_id FROM transcription_jobs "
        "WHERE id = $1 AND ($2::text IS NULL OR status = $2)",
        job_id,
        only_if,
    )
    if key_id is not None:
        await increment_spend(key_id, usd, conn=conn)


async def db_set_item_status(
    conn: asyncpg.Connection, item_id: UUID, status: str, error: str | None = None
) -> None:
    await conn.execute(
        "UPDATE source_items SET status = $2, error = $3, updated_at = now() WHERE id = $1",
        item_id,
        status,
        error,
    )
