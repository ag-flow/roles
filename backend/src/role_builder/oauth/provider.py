"""Échange des codes et des jetons ; la forme des demandes est vérifiée par le paquet `mcp`."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import asyncpg
import structlog
from mcp.server.auth.provider import AuthorizationCode, RefreshToken, TokenError
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from role_builder.auth.api_keys import hash_key
from role_builder.db_helpers.oauth import db_find_token, db_trade_token
from role_builder.oauth import tokens
from role_builder.oauth.clients import is_known_client

log = structlog.get_logger(__name__)


class TokenProvider:
    """La part du `OAuthAuthorizationServerProvider` de `mcp` qu'emploie l'échange."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        # Sans relire son document : le code ou le jeton est déjà lié à ce client, et une
        # panne de claude.ai ne doit pas couper les accès en place.
        if not is_known_client(client_id):
            return None
        return OAuthClientInformationFull(
            client_id=client_id, redirect_uris=None, token_endpoint_auth_method="none"
        )

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        row = await self._find(client, authorization_code, "code")
        return row and AuthorizationCode(
            code=authorization_code,
            scopes=[],
            expires_at=row["expires_at"].timestamp(),
            client_id=row["client_id"],
            code_challenge=row["code_challenge"],
            redirect_uri=row["redirect_uri"],
            redirect_uri_provided_explicitly=True,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        return await self._trade(authorization_code.code)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        row = await self._find(client, refresh_token, "refresh")
        return row and RefreshToken(
            token=refresh_token,
            client_id=row["client_id"],
            scopes=[],
            expires_at=int(row["expires_at"].timestamp()),
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        return await self._trade(refresh_token.token)

    async def _find(
        self, client: OAuthClientInformationFull, token: str, kind: str
    ) -> dict[str, Any] | None:
        row = await db_find_token(hash_key(token), kind=kind, pool=self._pool)
        return row if row and row["client_id"] == client.client_id else None

    async def _trade(self, token: str) -> OAuthToken:
        access, refresh = tokens.new_access_token(), tokens.new_refresh_token()
        now = datetime.now(UTC)
        traded = await db_trade_token(
            hash_key(token),
            access_hash=hash_key(access),
            access_expires_at=now + tokens.ACCESS_LIFETIME,
            refresh_hash=hash_key(refresh),
            refresh_expires_at=now + tokens.REFRESH_LIFETIME,
            pool=self._pool,
        )
        if not traded:
            log.warning("oauth.token_replayed")
            raise TokenError("invalid_grant", "already used or expired")
        return OAuthToken(
            access_token=access,
            refresh_token=refresh,
            expires_in=int(tokens.ACCESS_LIFETIME.total_seconds()),
        )
