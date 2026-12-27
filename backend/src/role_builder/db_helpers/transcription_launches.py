"""Demandes acceptées par un service de transcription, donc payées (cf. migration 0021)."""

from __future__ import annotations

from uuid import UUID

import asyncpg


async def db_record_launch(
    job_id: UUID, provider_job_id: str | None, *, conn: asyncpg.Connection
) -> None:
    """Compte dans le rythme la demande acceptée par le service, une fois même si rejoué.

    `provider_job_id` permet de la relire après une interruption. None : le service a
    déjà tout transcrit, et c'est le début de la demande qui compte, non sa fin.
    """
    await conn.execute(
        """
        WITH job AS (
            UPDATE transcription_jobs SET provider_job_id = $2, updated_at = now()
            WHERE id = $1 AND ($2::text IS NULL OR provider_job_id IS DISTINCT FROM $2)
            RETURNING transcription_key_id, claimed_at
        )
        INSERT INTO transcription_launches (transcription_key_id, user_id, launched_at)
        SELECT uk.id, uk.user_id, CASE WHEN $2::text IS NULL THEN job.claimed_at ELSE now() END
        FROM job
        JOIN user_transcription_keys uk ON uk.id = job.transcription_key_id
        WHERE $2::text IS NOT NULL OR NOT EXISTS (
            SELECT 1 FROM transcription_launches l
            WHERE l.transcription_key_id = uk.id AND l.launched_at = job.claimed_at)
        """,
        job_id,
        provider_job_id,
    )


async def db_forget_provider_job(job_id: UUID, *, pool: asyncpg.Pool) -> None:
    """Oublie une demande qui n'aboutira pas : il faudra en refaire une."""
    await pool.execute(
        "UPDATE transcription_jobs SET provider_job_id = NULL, updated_at = now() WHERE id = $1",
        job_id,
    )
