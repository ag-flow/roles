"""Middleware ASGI : tant qu'aucun compte n'existe, seule l'inscription répond."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import asyncpg

from role_builder.config import settings
from role_builder.db import db_pool
from role_builder.db_helpers import users as db_users

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]

# La sonde de santé reste ouverte : Docker déclarerait sinon le conteneur en
# panne, et l'interface qui porte le formulaire ne démarrerait jamais.
_OPEN_PATHS = frozenset({"/health", "/health/", "/api/auth/bootstrap"})


class BootstrapGate:
    """Refuse toute autre route avant la création du premier compte."""

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self._app = app
        # Retenu seulement une fois ouvert : les comptes ne sont vidés qu'au
        # démarrage, donc un « oui » reste vrai toute la vie du pool.
        self._opened_for: asyncpg.Pool | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan" or await self._is_open(scope["path"]):
            await self._app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            await _send_503(send)

    async def _is_open(self, path: str) -> bool:
        if settings.disable_auth or not settings.auth_local_enabled or path in _OPEN_PATHS:
            return True
        pool = db_pool.pool
        if self._opened_for is not pool and await db_users.has_account(pool=pool):
            self._opened_for = pool
        return self._opened_for is pool


async def _send_503(send: Send) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 503,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    body = json.dumps({"detail": "first account required"}).encode()
    await send({"type": "http.response.body", "body": body})
