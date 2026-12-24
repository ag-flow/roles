"""Contrôle d'accès du MCP : jeton OAuth de Claude ou clé d'API d'une personne.

Un middleware ASGI et non une dépendance FastAPI : le MCP est une
sous-application montée, que les dépendances n'atteignent pas.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException

from role_builder.auth.dependencies import get_mcp_caller
from role_builder.oauth.address import challenge

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]


class MCPAuthMiddleware:
    """Refuse toute demande sans accès valable et transmet qui la présente."""

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return
        if scope["type"] != "http":
            # MCP n'emploie pas de websocket : le laisser passer ouvrirait un
            # chemin que la vérification ci-dessous ne couvre pas.
            await send({"type": "websocket.close", "code": 1008})
            return
        header = dict(scope["headers"]).get(b"authorization")
        try:
            caller = await get_mcp_caller(header.decode("latin-1") if header else None)
        except HTTPException as exc:
            await self._refuse(send, exc.status_code)
            return
        scope.setdefault("state", {})["caller"] = caller
        await self._app(scope, receive, send)

    @staticmethod
    async def _refuse(send: Send, status: int) -> None:
        headers = [
            (b"content-type", b"application/json"),
            (b"www-authenticate", challenge().encode("latin-1")),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
