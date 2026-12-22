"""Accès asyncpg à `transcription_results` (cf. migration 0014)."""

from __future__ import annotations

from datetime import date, datetime

import asyncpg


async def db_ensure_partition(day: date, *, pool: asyncpg.Pool) -> bool:
    """Crée la partition du jour ; False si elle existe ou ne peut pas l'être."""
    async with pool.acquire() as conn:
        return bool(await conn.fetchval("SELECT ensure_transcription_results_partition($1)", day))


async def db_drop_results_before(cutoff: datetime, *, pool: asyncpg.Pool) -> int:
    """Supprime les partitions entièrement antérieures à `cutoff`, rend leur nombre."""
    async with pool.acquire() as conn:
        return int(await conn.fetchval("SELECT drop_transcription_results_before($1)", cutoff))
