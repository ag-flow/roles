"""Client à rappeler : un vrai serveur HTTP qui note ce qu'il reçoit."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field


@dataclass
class CallbackServer:
    port: int = 0
    # Réponses à donner, dans l'ordre ; 200 ensuite. None : ne répond jamais.
    answers: list[int | None] = field(default_factory=list)
    received: list[tuple[str, dict[str, str], bytes]] = field(default_factory=list)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode().split("\r\n")
            headers = dict(line.split(": ", 1) for line in head[1:] if line)
            headers = {name.lower(): value for name, value in headers.items()}
            body = await reader.readexactly(int(headers.get("content-length", 0)))
            self.received.append((head[0], headers, body))
            status = self.answers.pop(0) if self.answers else 200
            if status is None:
                await reader.read()
                return
            writer.write(
                f"HTTP/1.1 {status} X\r\nLocation: {self.url}/ailleurs\r\n"
                "Content-Length: 0\r\nConnection: close\r\n\r\n".encode()
            )
            await writer.drain()
        finally:
            writer.close()


@asynccontextmanager
async def callback_server(*answers: int | None) -> AsyncIterator[CallbackServer]:
    state = CallbackServer(answers=list(answers))
    server = await asyncio.start_server(state.handle, "127.0.0.1", 0)
    state.port = server.sockets[0].getsockname()[1]
    try:
        yield state
    finally:
        server.close()
