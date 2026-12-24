"""Connexion de Claude par OAuth : parcours complet, refus et retrait."""

# ruff: noqa: F811 — la fixture `pool` est importée puis reçue en paramètre.
from __future__ import annotations

import base64
import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlsplit

import asyncpg
import httpx
import pytest
import structlog
from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.auth import OAuthClientMetadata

from role_builder.auth.accounts import apply_prune
from role_builder.config import settings
from role_builder.oauth import clients
from role_builder.oauth.address import public_origin
from tests.accounts_helpers import FORM, api, configure
from tests.mcp_server.test_mcp_server import _server
from tests.services.acquisition.conftest import pool  # noqa: F401

SITE = "https://roles.test"
CLAUDE = "https://claude.ai/oauth/mcp-oauth-client-metadata"
CLAUDE_CODE = "https://claude.ai/oauth/claude-code-client-metadata"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
# Tels que publiés par claude.ai le 24 décembre 2026.
DOCUMENTS = {
    CLAUDE: {"client_id": CLAUDE, "client_name": "Claude", "redirect_uris": [CALLBACK]},
    CLAUDE_CODE: {
        "client_id": CLAUDE_CODE,
        "client_name": "Claude Code",
        "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"],
    },
}
VERIFIER = "v" * 50
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
)
REQUEST = {
    "client_id": CLAUDE,
    "redirect_uri": CALLBACK,
    "response_type": "code",
    "code_challenge": CHALLENGE,
    "code_challenge_method": "S256",
    "state": "etat-1",
    "resource": f"{SITE}/mcp",
}


@pytest.fixture
def documents(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Ce que claude.ai publie ; chaque test peut y changer une réponse."""
    published: dict[str, Any] = dict(DOCUMENTS)

    def answer(request: httpx.Request) -> httpx.Response:
        found = published.get(str(request.url))
        if isinstance(found, httpx.Response):
            return found
        return httpx.Response(200, json=found) if found else httpx.Response(404)

    monkeypatch.setattr(clients, "transport", lambda: httpx.MockTransport(answer))
    return published


@pytest.fixture
async def site(
    pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch, documents: dict[str, Any]
) -> AsyncIterator[httpx.AsyncClient]:
    """Le site, avec la session d'une personne connectée."""
    configure(monkeypatch)
    monkeypatch.setattr(settings, "public_url", SITE)
    async with api(pool, monkeypatch) as http:
        token = (await http.post("/api/auth/bootstrap", json=FORM)).json()["access_token"]
        http.headers["Authorization"] = f"Bearer {token}"
        yield http


async def _answer(site: httpx.AsyncClient, *, approve: bool = True, **changes: Any) -> dict:
    """Réponse de la personne ; rend les paramètres de l'adresse de retour."""
    params = {**REQUEST, **changes}
    response = await site.post("/api/oauth/request", params=params, json={"approve": approve})
    assert response.status_code == 200, response.text
    target = response.json()["redirect_to"]
    assert target.startswith(params["redirect_uri"] + "?")
    return dict(parse_qsl(urlsplit(target).query))


async def _trade(site: httpx.AsyncClient, **form: str) -> httpx.Response:
    """Appel de Claude, sans la session de la personne."""
    return await site.post(
        "/oauth/token", data={"client_id": CLAUDE, **form}, headers={"Authorization": ""}
    )


async def _trade_code(site: httpx.AsyncClient, code: str, **changes: str) -> httpx.Response:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": CALLBACK,
        "code_verifier": VERIFIER,
        **changes,
    }
    return await _trade(site, **form)


async def _refresh(site: httpx.AsyncClient, token: str, **changes: str) -> httpx.Response:
    return await _trade(site, grant_type="refresh_token", refresh_token=token, **changes)


async def _connect(site: httpx.AsyncClient) -> dict[str, Any]:
    response = await _trade_code(site, (await _answer(site))["code"])
    assert response.status_code == 200, response.text
    return response.json()


async def _mcp_status(token: str) -> httpx.Response:
    async with (
        _server() as transport,
        httpx.AsyncClient(transport=transport, base_url=SITE) as http,
    ):
        return await http.post(
            "/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
            },
        )


async def test_mcp_client_connects_knowing_only_the_address(
    site: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    """Le client officiel découvre tout seul, comme Claude, puis envoie un travail."""
    returned: dict[str, str] = {}

    async def open_page(url: str) -> None:
        assert url.startswith(f"{SITE}/oauth/authorize?")
        query = {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}
        returned.update(await _answer(site, **query))

    async def come_back() -> tuple[str, str | None]:
        return returned["code"], returned.get("state")

    class Storage:
        tokens = client = None

        async def get_tokens(self) -> Any:
            return self.tokens

        async def set_tokens(self, tokens: Any) -> None:
            self.tokens = tokens

        async def get_client_info(self) -> Any:
            return self.client

        async def set_client_info(self, client_info: Any) -> None:
            self.client = client_info

    auth = OAuthClientProvider(
        server_url=f"{SITE}/mcp",
        client_metadata=OAuthClientMetadata(
            redirect_uris=[CALLBACK], token_endpoint_auth_method="none"
        ),
        storage=Storage(),
        redirect_handler=open_page,
        callback_handler=come_back,
        client_metadata_url=CLAUDE,
    )

    async with _server() as mcp:

        class Front(httpx.AsyncBaseTransport):
            """Comme le site : /mcp d'un côté, le reste de l'autre."""

            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                # La reprise après le 401 renvoie la même demande, déjà réécrite.
                if request.url.path not in ("/mcp", "/mcp/"):
                    return await site._transport.handle_async_request(request)
                request.url = request.url.copy_with(path="/mcp/")
                return await mcp.handle_async_request(request)

        @asynccontextmanager
        async def session() -> AsyncIterator[ClientSession]:
            def factory(headers: Any = None, timeout: Any = None, auth: Any = None) -> Any:
                return httpx.AsyncClient(transport=Front(), headers=headers, auth=auth)

            async with (
                streamablehttp_client(
                    f"{SITE}/mcp", auth=auth, httpx_client_factory=factory
                ) as (read, write, _),
                ClientSession(read, write) as opened,
            ):
                await opened.initialize()
                yield opened

        async with session() as claude:
            result = await claude.call_tool("roles__submit_job", {"url": "https://youtu.be/abc"})
            assert not result.isError

    # Au nom de la personne : elle voit le travail sur son écran.
    assert len((await site.get("/api/jobs")).json()) == 1


async def test_person_sees_who_asks_before_answering(site: httpx.AsyncClient) -> None:
    changes = {"client_id": CLAUDE_CODE, "redirect_uri": "http://localhost:3118/callback"}

    response = await site.get("/api/oauth/request", params={**REQUEST, **changes})

    assert response.json() == {
        "client_host": "claude.ai",
        "redirect_host": "localhost",
        "username": FORM["username"],
    }


async def test_refusal_gives_no_access(site: httpx.AsyncClient, pool: asyncpg.Pool) -> None:
    returned = await _answer(site, approve=False)

    assert returned == {"error": "access_denied", "state": "etat-1"}
    assert await pool.fetchval("SELECT count(*) FROM oauth_grants") == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"code_challenge": None},
        {"code_challenge_method": None},
        {"code_challenge_method": "plain"},
        {"code_challenge": "court"},
        {"response_type": "token"},
        {"resource": "https://ailleurs.test/mcp"},
        {"client_id": "https://claude.ai.pirate.test/oauth/x"},
        {"client_id": "https://claude.ai/oauth/../share/x"},
        {"client_id": "https://claude.ai/oauth/x?u=http://10.0.0.1"},
        {"client_id": "http://claude.ai/oauth/mcp-oauth-client-metadata"},
        {"client_id": "https://claude.ai/oauth/inconnu"},
        {"redirect_uri": "https://pirate.test/"},
        {"redirect_uri": CALLBACK + "/x"},
        {"redirect_uri": CALLBACK + "?x=1"},
        {"redirect_uri": "http://localhost:3118/callback"},
        {"client_id": CLAUDE_CODE, "redirect_uri": "http://localhost:3118/autre"},
        {"client_id": CLAUDE_CODE, "redirect_uri": "http://localhost:80@pirate.test/callback"},
        {"client_id": CLAUDE_CODE, "redirect_uri": "http://pirate.test:3118/callback"},
        {"client_id": CLAUDE_CODE, "redirect_uri": "https://localhost:3118/callback"},
        {"client_id": CLAUDE_CODE, "redirect_uri": "http://localhost:99999/callback"},
    ],
)
async def test_dubious_request_is_refused_without_redirection(
    site: httpx.AsyncClient, pool: asyncpg.Pool, changes: dict[str, str | None]
) -> None:
    params = {name: value for name, value in {**REQUEST, **changes}.items() if value is not None}

    shown = await site.get("/api/oauth/request", params=params)
    answered = await site.post("/api/oauth/request", params=params, json={"approve": True})

    assert (shown.status_code, answered.status_code) == (400, 400)
    assert "redirect_to" not in answered.text
    assert await pool.fetchval("SELECT count(*) FROM oauth_grants") == 0


async def test_repeated_parameter_is_refused(site: httpx.AsyncClient) -> None:
    params = [*REQUEST.items(), ("redirect_uri", CALLBACK)]

    assert (await site.get("/api/oauth/request", params=params)).status_code == 400


@pytest.mark.parametrize(
    "document",
    [
        httpx.Response(302, headers={"location": "http://10.0.0.1/"}),
        httpx.Response(200, content=b"<html>"),
        httpx.Response(200, json={**DOCUMENTS[CLAUDE], "client_name": "x" * 30_000}),
        httpx.Response(200, json={**DOCUMENTS[CLAUDE], "client_id": CLAUDE_CODE}),
    ],
)
async def test_unusable_identity_is_refused(
    site: httpx.AsyncClient, documents: dict[str, Any], document: httpx.Response
) -> None:
    documents[CLAUDE] = document

    assert (await site.get("/api/oauth/request", params=REQUEST)).status_code == 400


async def test_only_a_signed_in_person_can_answer(site: httpx.AsyncClient) -> None:
    key = (await site.post("/api/api-keys", json={"name": "k"})).json()["key"]
    access = (await _connect(site))["access_token"]

    codes = [
        (
            await site.post(
                "/api/oauth/request",
                params=REQUEST,
                json={"approve": True},
                headers={"Authorization": header},
            )
        ).status_code
        for header in ("", f"Bearer {key}", f"Bearer {access}")
    ]

    assert codes == [401, 403, 403]


@pytest.mark.parametrize(
    "changes",
    [
        {"code_verifier": "w" * 50},
        {"redirect_uri": "https://pirate.test/"},
        {"client_id": CLAUDE_CODE},
        {"client_id": "https://pirate.test/"},
        {"code": "mcpac_inconnu"},
    ],
)
async def test_code_is_useless_to_anyone_else(
    site: httpx.AsyncClient, changes: dict[str, str]
) -> None:
    code = (await _answer(site))["code"]

    refused = await _trade_code(site, **{"code": code, **changes})

    assert refused.status_code in (400, 401)
    assert "access_token" not in refused.text
    assert (await _trade_code(site, code)).status_code == 200


async def test_code_used_twice_closes_the_access(site: httpx.AsyncClient) -> None:
    code = (await _answer(site))["code"]
    tokens = (await _trade_code(site, code)).json()
    assert (await _mcp_status(tokens["access_token"])).status_code == 200

    replayed = await _trade_code(site, code)

    assert (replayed.status_code, replayed.json()["error"]) == (400, "invalid_grant")
    assert (await _mcp_status(tokens["access_token"])).status_code == 401


async def test_refresh_token_changes_at_each_use_and_its_replay_closes_the_access(
    site: httpx.AsyncClient,
) -> None:
    first = await _connect(site)
    second = (await _refresh(site, first["refresh_token"])).json()
    assert second["refresh_token"] != first["refresh_token"]
    assert (await _mcp_status(second["access_token"])).status_code == 200

    replayed = await _refresh(site, first["refresh_token"])

    assert (replayed.status_code, replayed.json()["error"]) == (400, "invalid_grant")
    assert (await _mcp_status(second["access_token"])).status_code == 401
    assert (await _refresh(site, second["refresh_token"])).json()["error"] == "invalid_grant"


async def test_expired_tokens_open_nothing(site: httpx.AsyncClient, pool: asyncpg.Pool) -> None:
    code = (await _answer(site))["code"]
    tokens = await _connect(site)
    await pool.execute("UPDATE oauth_tokens SET expires_at = now() - interval '1 second'")

    refused = [await _trade_code(site, code), await _refresh(site, tokens["refresh_token"])]

    assert [r.json()["error"] for r in refused] == ["invalid_grant", "invalid_grant"]
    assert (await _mcp_status(tokens["access_token"])).status_code == 401


async def test_refresh_token_does_not_open_the_mcp(site: httpx.AsyncClient) -> None:
    assert (await _mcp_status((await _connect(site))["refresh_token"])).status_code == 401


async def test_token_of_another_address_is_refused(
    site: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = (await _connect(site))["access_token"]
    monkeypatch.setattr(settings, "public_url", "https://autre.test")

    assert (await _mcp_status(token)).status_code == 401


async def test_deleted_account_loses_its_applications(
    site: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    token = (await _connect(site))["access_token"]

    await apply_prune("2026-12-24", pool=pool)
    await site.post("/api/auth/bootstrap", json=FORM)

    assert (await _mcp_status(token)).status_code == 401


@pytest.mark.parametrize(
    "path",
    ["/api/jobs", "/api/api-keys", "/api/credentials", "/api/retention", "/api/oauth/apps"],
)
async def test_token_opens_the_mcp_only(site: httpx.AsyncClient, path: str) -> None:
    token = (await _connect(site))["access_token"]

    response = await site.get(path, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 403


async def test_application_is_listed_then_revoked_at_once(
    site: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    await _answer(site)  # un accord dont le code n'a pas servi
    token = (await _connect(site))["access_token"]
    await _mcp_status(token)

    [app] = (await site.get("/api/oauth/apps")).json()
    assert (app["client_name"], app["last_used_at"] is not None) == ("Claude", True)
    owner = await pool.fetchval("SELECT user_id FROM oauth_grants LIMIT 1")
    await pool.execute("UPDATE oauth_grants SET user_id = gen_random_uuid()")
    assert (await site.get("/api/oauth/apps")).json() == []
    assert (await site.delete(f"/api/oauth/apps/{app['id']}")).status_code == 404
    assert (await _mcp_status(token)).status_code == 200
    await pool.execute("UPDATE oauth_grants SET user_id = $1", owner)

    assert (await site.delete(f"/api/oauth/apps/{app['id']}")).status_code == 204
    assert (await _mcp_status(token)).status_code == 401


async def test_nothing_secret_is_stored_or_logged(
    site: httpx.AsyncClient, pool: asyncpg.Pool
) -> None:
    with structlog.testing.capture_logs() as logs:
        code = (await _answer(site))["code"]
        tokens = (await _trade_code(site, code)).json()
        await _trade_code(site, code)
        await _connect(site)

    rows = await pool.fetch("SELECT t::text AS t FROM oauth_tokens t")
    written = str([row["t"] for row in rows]) + str(logs)
    assert rows
    for secret in (code, tokens["access_token"], tokens["refresh_token"]):
        assert secret not in written


@pytest.mark.parametrize(
    "address",
    ["", "http://192.168.10.224:8411", "https://u:p@x.test", "https://x.test/sous", "n'importe"],
)
async def test_without_a_public_address_only_keys_work(
    site: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    key = (await site.post("/api/api-keys", json={"name": "k"})).json()["key"]
    monkeypatch.setattr(settings, "public_url", address)

    paths = ["oauth-protected-resource", "oauth-protected-resource/mcp"]
    for path in [*paths, "oauth-authorization-server"]:
        assert (await site.get(f"/.well-known/{path}")).status_code == 404
    assert (await site.get("/api/oauth/request", params=REQUEST)).status_code == 404
    assert (await _trade_code(site, "x")).status_code == 404
    refused = await _mcp_status("x")
    assert (refused.status_code, refused.headers["www-authenticate"]) == (401, "Bearer")
    assert (await _mcp_status(key)).status_code == 200


@pytest.mark.parametrize(
    ("address", "origin"),
    [
        ("https://Roles.Test:443/", SITE),
        ("https://roles.test:8443", "https://roles.test:8443"),
        ("http://localhost:3000", "http://localhost:3000"),
    ],
)
def test_public_address_is_written_as_clients_do(
    monkeypatch: pytest.MonkeyPatch, address: str, origin: str
) -> None:
    monkeypatch.setattr(settings, "public_url", address)

    assert public_origin() == origin


async def test_discovery_says_what_claude_expects(site: httpx.AsyncClient) -> None:
    refused = await _mcp_status("x")
    pointer = refused.headers["www-authenticate"].split('"')[1]
    resource = (await site.get(urlsplit(pointer).path)).json()
    server = (await site.get("/.well-known/oauth-authorization-server")).json()

    assert pointer == f"{SITE}/.well-known/oauth-protected-resource/mcp"
    assert (resource["resource"], resource["authorization_servers"]) == (f"{SITE}/mcp", [SITE])
    assert server["issuer"] == SITE
    assert server["client_id_metadata_document_supported"] is True
    assert "none" in server["token_endpoint_auth_methods_supported"]
    assert server["code_challenge_methods_supported"] == ["S256"]
