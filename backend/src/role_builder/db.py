"""Async PostgreSQL connection pool."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg

from role_builder.config import settings


@asynccontextmanager
async def db_connection(source: asyncpg.Pool | asyncpg.Connection) -> AsyncIterator[asyncpg.Connection]:
    """Connexion prise dans le pool, ou celle reçue pour écrire dans la transaction de l'appelant."""
    if isinstance(source, asyncpg.Connection):
        yield source
        return
    async with source.acquire() as conn:
        yield conn


class DBPool:
    """Wrapper around asyncpg pool tied to the app lifespan."""

    def __init__(self) -> None:
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        """Create the pool. Called once at app startup."""
        self._pool = await asyncpg.create_pool(
            dsn=settings.database_url,
            min_size=2,
            max_size=10,
        )

    async def disconnect(self) -> None:
        """Close the pool. Called once at app shutdown."""
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    @property
    def pool(self) -> asyncpg.Pool:
        """Return the active pool. Raises RuntimeError if disconnected."""
        if self._pool is None:
            raise RuntimeError("DB pool not connected")
        return self._pool


db_pool = DBPool()
