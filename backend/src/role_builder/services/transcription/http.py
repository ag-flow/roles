"""Ce que les appels aux services de transcription ont en commun."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import httpx

_CHUNK = 1024 * 1024


def transport() -> httpx.AsyncBaseTransport:
    return httpx.AsyncHTTPTransport(retries=2)


async def chunks(audio: Path) -> AsyncIterator[bytes]:
    with await asyncio.to_thread(audio.open, "rb") as file:
        while chunk := await asyncio.to_thread(file.read, _CHUNK):
            yield chunk
