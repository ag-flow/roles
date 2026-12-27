"""Une base que l'on peut couper pour de vrai : un relais TCP entre le pool et PostgreSQL."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

import asyncpg


class CuttableDatabase:
    """`pool` passe par le relais ; `cut` ferme tout et refuse, comme un redémarrage."""

    pool: asyncpg.Pool

    def __init__(self, host: str, port: int) -> None:
        self._target = (host, port)
        self._writers: set[asyncio.StreamWriter] = set()
        self._server: asyncio.Server | None = None
        self.refused = 0
        self._down = False
        self._frozen: set[asyncio.StreamWriter] = set()
        self._lose_commit: int | None = None

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._relay, "127.0.0.1", 0)
        return int(self._server.sockets[0].getsockname()[1])

    def cut(self) -> None:
        self._down = True
        for writer in list(self._writers):
            writer.close()

    def freeze(self) -> None:
        """Les connexions ouvertes se taisent sans se fermer ; les nouvelles marchent."""
        self._frozen |= self._writers

    def lose_answer_of_commit(self, rank: int) -> None:
        """Coupe après le `rank`-ième commit à venir : validé, mais sa réponse est perdue."""
        self._lose_commit = rank

    def restore(self) -> None:
        self._down = False

    async def stop(self) -> None:
        self.cut()
        if self._server is not None:
            self._server.close()

    async def _relay(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._down:
            self.refused += 1
            writer.close()
            return
        up_reader, up_writer = await asyncio.open_connection(*self._target)
        ends = {writer, up_writer}
        self._writers |= ends
        try:
            await asyncio.gather(
                self._copy(reader, up_writer, writer), self._copy(up_reader, writer, writer)
            )
        finally:
            self._writers -= ends

    async def _copy(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        client: asyncio.StreamWriter,
    ) -> None:
        with contextlib.suppress(OSError):
            while data := await reader.read(65536):
                if writer in self._frozen:
                    continue
                if writer is client and self._lose_commit == 0:
                    self._lose_commit = None
                    client.close()
                    break
                if writer is not client and b"COMMIT;" in data and self._lose_commit:
                    self._lose_commit -= 1
                writer.write(data)
                await writer.drain()
        writer.close()


@contextlib.asynccontextmanager
async def cuttable(pool: asyncpg.Pool) -> AsyncIterator[CuttableDatabase]:
    """Un second pool vers la base de `pool`, coupable sans gêner celui-ci."""
    async with pool.acquire() as conn:
        # Pas d'API publique pour relire l'adresse et le mot de passe d'un pool.
        (host, port), params = conn._con._addr, conn._con._params  # noqa: SLF001
    database = CuttableDatabase(host, port)
    database.pool = await asyncpg.create_pool(
        host="127.0.0.1",
        port=await database.start(),
        user=params.user,
        password=params.password,
        database=params.database,
        ssl=False,
        min_size=1,
        max_size=5,
    )
    try:
        yield database
    finally:
        database.pool.terminate()
        await database.stop()
