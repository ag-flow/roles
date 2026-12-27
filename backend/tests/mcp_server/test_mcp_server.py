"""Serveur MCP, éprouvé avec le client officiel et la clé d'API d'une personne."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from starlette.applications import Starlette
from starlette.routing import Mount

from role_builder.config import settings
from role_builder.mcp_server.auth_middleware import MCPAuthMiddleware
from role_builder.mcp_server.server import build_mcp
from tests.test_jobs import CHANNEL, VIDEO, _discover, _set, client  # noqa: F401


@asynccontextmanager
async def _server() -> AsyncIterator[httpx.ASGITransport]:
    server = build_mcp()
    app = Starlette(routes=[Mount("/mcp", MCPAuthMiddleware(server.streamable_http_app()))])
    async with server.session_manager.run():
        yield httpx.ASGITransport(app=app)


@asynccontextmanager
async def _session(client: httpx.AsyncClient) -> AsyncIterator[ClientSession]:
    async with _server() as transport:

        def factory(headers: Any = None, timeout: Any = None, auth: Any = None) -> Any:
            return httpx.AsyncClient(transport=transport, headers=headers, timeout=timeout)

        headers = {"Authorization": client.headers["Authorization"]}
        async with (
            streamablehttp_client(
                "http://test/mcp/", headers=headers, httpx_client_factory=factory
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            yield session


async def _call(session: ClientSession, tool: str, **arguments: Any) -> dict[str, Any]:
    result = await session.call_tool(tool, arguments)
    text = result.content[0].text  # type: ignore[union-attr]
    assert not result.isError, text
    return json.loads(text)


async def _refusal(session: ClientSession, tool: str, **arguments: Any) -> str:
    result = await session.call_tool(tool, arguments)
    assert result.isError
    return result.content[0].text  # type: ignore[union-attr]


async def test_only_these_tools_are_offered(client: httpx.AsyncClient, pool: asyncpg.Pool) -> None:
    async with _session(client) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}

    assert set(tools) == {
        "roles__submit_job",
        "roles__get_result",
        "roles__list_videos",
        "roles__get_results",
    }
    assert set(tools["roles__submit_job"].inputSchema["properties"]) == {"url", "callback"}
    assert set(tools["roles__get_result"].inputSchema["properties"]) == {"id", "offset"}


async def test_link_is_submitted_followed_then_read(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    async with _session(client) as session:
        job = await _call(session, "roles__submit_job", url=VIDEO)
        await _discover(pool, 1)
        followed = await _call(session, "roles__get_result", id=job["id"])
        video = await _call(session, "roles__get_result", id=followed["videos"][0]["id"])

    # Le travail est à la personne : l'écran et l'API le montrent aussi.
    assert [j["id"] for j in (await client.get("/api/jobs")).json()] == [job["id"]]
    assert followed["counts"]["total"] == 1
    assert followed["next_offset"] is None
    assert video["status"] == "in_progress"


async def test_link_is_submitted_with_a_callback(
    client: httpx.AsyncClient, pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "secret_encryption_key", Fernet.generate_key().decode())
    target = {
        "url": "https://client.example/fini/{id}",
        "headers": {"Authorization": "Bearer jeton-du-client"},
        "hmac_secret": "secret-du-client",
    }
    async with _session(client) as session:
        job = await _call(session, "roles__submit_job", url=VIDEO, callback=target)
        followed = await _call(session, "roles__get_result", id=job["id"])
        bad = {**target, "url": "ftp://client.example"}
        assert "callback" in await _refusal(session, "roles__submit_job", url=VIDEO, callback=bad)

    assert followed["callback"] == {
        "status": "waiting",
        "attempts": 0,
        "next_attempt_at": None,
        "last_error": None,
    }
    assert await pool.fetchval("SELECT count(*) FROM acquisition_requests") == 1


async def test_big_channel_is_listed_by_pages(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    async with _session(client) as session:
        job = await _call(session, "roles__submit_job", url=CHANNEL)
        await _discover(pool, 150)
        first = await _call(session, "roles__get_result", id=job["id"])
        second = await _call(
            session, "roles__get_result", id=job["id"], offset=first["next_offset"]
        )

    assert (len(first["videos"]), first["next_offset"]) == (100, 100)
    assert (len(second["videos"]), second["next_offset"]) == (50, None)
    assert len({v["id"] for v in first["videos"] + second["videos"]}) == 150


async def test_failed_video_gives_its_reason(client: httpx.AsyncClient, pool: asyncpg.Pool) -> None:
    async with _session(client) as session:
        job = await _call(session, "roles__submit_job", url=CHANNEL)
        await _discover(pool, 2)
        await _set(pool, "v0", "failed", "vidéo privée")
        videos = (await _call(session, "roles__get_result", id=job["id"]))["videos"]

    assert sorted((v["status"], v["error"]) for v in videos) == [
        ("failed", "vidéo privée"),
        ("in_progress", None),
    ]


async def test_job_and_video_of_someone_else_are_unknown(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    async with _session(client) as session:
        job = await _call(session, "roles__submit_job", url=VIDEO)
        await _discover(pool, 1)
        video_id = str(await pool.fetchval("SELECT id FROM source_items"))
        await pool.execute("UPDATE acquisition_requests SET user_id = $1", uuid4())

        for unknown in (job["id"], video_id, str(uuid4())):
            assert "UNKNOWN_ID" in await _refusal(session, "roles__get_result", id=unknown)


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("https://example.org/v", "UNSUPPORTED_PLATFORM"),
        ("javascript://youtube.com/%0aalert(1)", "https://"),
        ("", "url"),
    ],
)
async def test_refused_link_creates_nothing(
    client: httpx.AsyncClient, pool: asyncpg.Pool, url: str, reason: str
) -> None:
    async with _session(client) as session:
        assert reason in await _refusal(session, "roles__submit_job", url=url)

    assert await pool.fetchval("SELECT count(*) FROM acquisition_requests") == 0


@pytest.mark.parametrize("header", [None, "Bearer ", "Bearer roles_inconnue", "Basic eDp5"])
async def test_without_a_valid_key_nothing_answers(
    client: httpx.AsyncClient, pool: asyncpg.Pool, header: str | None
) -> None:
    async with _server() as transport, httpx.AsyncClient(transport=transport) as http:
        response = await http.post(
            "http://test/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Authorization": header} if header is not None else {},
        )

    assert response.status_code == 401
    assert "tools" not in response.text


async def test_deleted_key_is_refused_at_once(
    client: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    async with _server() as transport, httpx.AsyncClient(transport=transport) as http:
        await pool.execute("DELETE FROM api_keys")
        response = await http.post(
            "http://test/mcp/", headers={"Authorization": client.headers["Authorization"]}
        )

    assert response.status_code == 401
