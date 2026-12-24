"""Demande d'accès : vérifiée à l'affichage, puis de nouveau à la réponse de la personne."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

import asyncpg
from mcp.server.auth.provider import construct_redirect_uri
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.datastructures import QueryParams

from role_builder.auth.api_keys import hash_key
from role_builder.auth.dependencies import CurrentUser
from role_builder.db_helpers.oauth import db_create_grant
from role_builder.oauth import tokens
from role_builder.oauth.address import mcp_address
from role_builder.oauth.clients import ClientDocument, ClientRefusedError, fetch_client


class AccessRequestError(Exception):
    """Refus montré à la personne, jamais renvoyé à une adresse non vérifiée."""


class AuthorizationParams(BaseModel):
    """Paramètres de la demande ; les inconnus sont ignorés, comme l'exige la RFC 6749."""

    model_config = ConfigDict(extra="ignore")

    client_id: str = Field(max_length=200)
    redirect_uri: str = Field(max_length=500)
    response_type: Literal["code"]
    # Sans valeur par défaut : absente, elle voudrait dire « plain », qui ne protège rien.
    code_challenge_method: Literal["S256"]
    code_challenge: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    state: str | None = Field(default=None, max_length=2000)
    resource: str | None = None


@dataclass(frozen=True)
class AccessRequest:
    client: ClientDocument
    params: AuthorizationParams
    resource: str

    @property
    def redirect_host(self) -> str:
        return urlsplit(self.params.redirect_uri).hostname or ""

    @property
    def client_host(self) -> str:
        return urlsplit(self.client.client_id).hostname or ""


async def read_request(query: QueryParams, *, origin: str) -> AccessRequest:
    names = [name for name, _ in query.multi_items()]
    if len(names) != len(set(names)):
        raise AccessRequestError("un paramètre est donné deux fois")
    try:
        params = AuthorizationParams.model_validate(dict(query))
    except ValidationError as exc:
        wrong = ", ".join(sorted({str(error["loc"][0]) for error in exc.errors()}))
        raise AccessRequestError(f"paramètre absent ou refusé : {wrong}") from exc
    resource = mcp_address(origin)
    if params.resource is not None and params.resource != resource:
        raise AccessRequestError("la demande vise un autre service")
    try:
        client = await fetch_client(params.client_id)
    except ClientRefusedError as exc:
        raise AccessRequestError(str(exc)) from exc
    if not client.accepts(params.redirect_uri):
        raise AccessRequestError("l'adresse de retour n'appartient pas à cette application")
    return AccessRequest(client=client, params=params, resource=resource)


def refuse(request: AccessRequest) -> str:
    """Adresse de retour qui annonce le refus à l'application."""
    return construct_redirect_uri(
        request.params.redirect_uri, error="access_denied", state=request.params.state
    )


async def approve(request: AccessRequest, *, user: CurrentUser, pool: asyncpg.Pool) -> str:
    """Enregistre l'accès et rend l'adresse de retour, avec le code à échanger."""
    code = tokens.new_code()
    await db_create_grant(
        tenant_id=user.tenant_id,
        user_id=user.user_id,
        username=user.username,
        client_id=request.client.client_id,
        client_name=request.client.client_name[:100],
        resource=request.resource,
        code_hash=hash_key(code),
        code_expires_at=datetime.now(UTC) + tokens.CODE_LIFETIME,
        redirect_uri=request.params.redirect_uri,
        code_challenge=request.params.code_challenge,
        pool=pool,
    )
    return construct_redirect_uri(
        request.params.redirect_uri, code=code, state=request.params.state
    )
