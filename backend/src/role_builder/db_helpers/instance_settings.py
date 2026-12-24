"""Réglages du serveur modifiables à l'écran (`instance_settings`, une seule ligne)."""

from __future__ import annotations

from uuid import UUID

import asyncpg


async def db_get_retention(*, pool: asyncpg.Pool) -> dict[str, int] | None:
    """Durées choisies à l'écran ; None si personne ne les a encore réglées."""
    row = await pool.fetchrow(
        "SELECT audio_done_retention_h, audio_orphan_retention_h, result_retention_days "
        "FROM instance_settings"
    )
    return dict(row) if row is not None else None


async def db_save_retention(
    *,
    audio_done_retention_h: int,
    audio_orphan_retention_h: int,
    result_retention_days: int,
    updated_by: UUID,
    pool: asyncpg.Pool,
) -> None:
    await pool.execute(
        """
        INSERT INTO instance_settings
            (audio_done_retention_h, audio_orphan_retention_h, result_retention_days, updated_by)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (singleton) DO UPDATE
        SET audio_done_retention_h = EXCLUDED.audio_done_retention_h,
            audio_orphan_retention_h = EXCLUDED.audio_orphan_retention_h,
            result_retention_days = EXCLUDED.result_retention_days,
            updated_by = EXCLUDED.updated_by, updated_at = now()
        """,
        audio_done_retention_h,
        audio_orphan_retention_h,
        result_retention_days,
        updated_by,
    )
