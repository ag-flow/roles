"""Contrôle d'accès du MCP : ce qui n'est pas une requête HTTP."""

from __future__ import annotations

from typing import Any

from role_builder.mcp_server.auth_middleware import MCPAuthMiddleware


async def test_lifespan_passes_and_websocket_is_closed() -> None:
    """Le lifespan n'a pas de clé ; un websocket, lui, contournerait le contrôle."""
    seen: list[str] = []
    sent: list[dict[str, Any]] = []

    async def app(scope: Any, _receive: Any, _send: Any) -> None:
        seen.append(scope["type"])

    async def receive() -> dict[str, Any]:
        return {"type": "lifespan.startup"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    guarded = MCPAuthMiddleware(app)
    await guarded({"type": "lifespan"}, receive, send)
    await guarded({"type": "websocket", "headers": []}, receive, send)

    assert seen == ["lifespan"]
    assert [message["type"] for message in sent] == ["websocket.close"]
