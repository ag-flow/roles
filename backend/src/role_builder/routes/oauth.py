"""OAuth : découverte et échange des jetons, publics ; accord et retrait, en session."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator

from role_builder.auth.dependencies import CurrentUser, get_current_user
from role_builder.db import db_pool
from role_builder.db_helpers.oauth import db_delete_grant, db_list_grants
from role_builder.oauth.address import mcp_address, public_origin
from role_builder.oauth.provider import TokenProvider
from role_builder.oauth.requests import (
    AccessRequest,
    AccessRequestError,
    approve,
    read_request,
    refuse,
)
from role_builder.schemas.oauth import (
    AccessRequestOut,
    ConnectedAppOut,
    Decision,
    DecisionOut,
)

public_router = APIRouter()
router = APIRouter()
log = structlog.get_logger(__name__)


def _open_origin() -> str:
    origin = public_origin()
    if origin is None:
        raise HTTPException(status_code=404, detail="OAuth is not enabled on this instance")
    return origin


# Réservé à la session de l'écran : ni une clé ni un jeton ne doit pouvoir ouvrir d'accès.
SessionUser = Annotated[CurrentUser, Depends(get_current_user)]
Origin = Annotated[str, Depends(_open_origin)]


@public_router.get("/.well-known/oauth-protected-resource")
@public_router.get("/.well-known/oauth-protected-resource/mcp")
async def protected_resource(origin: Origin) -> dict[str, Any]:
    """Dit à Claude qui délivre les accès à ce MCP (RFC 9728)."""
    return {
        "resource": mcp_address(origin),
        "authorization_servers": [origin],
        "bearer_methods_supported": ["header"],
        "resource_name": "roles",
    }


@public_router.get("/.well-known/oauth-authorization-server")
async def authorization_server(origin: Origin) -> dict[str, Any]:
    """Dit à Claude comment demander un accès (RFC 8414)."""
    return {
        "issuer": origin,
        "authorization_endpoint": f"{origin}/oauth/authorize",
        "token_endpoint": f"{origin}/oauth/token",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        # Claude exige ces deux valeurs pour s'identifier par son document publié.
        "token_endpoint_auth_methods_supported": ["none"],
        "client_id_metadata_document_supported": True,
    }


@public_router.post("/oauth/token", dependencies=[Depends(_open_origin)])
async def exchange_token(request: Request) -> Response:
    provider = TokenProvider(db_pool.pool)
    return await TokenHandler(provider, ClientAuthenticator(provider)).handle(request)


async def _access_request(request: Request, user: SessionUser, origin: Origin) -> AccessRequest:
    try:
        return await read_request(request.query_params, origin=origin)
    except AccessRequestError as exc:
        log.warning("oauth.request_refused", user_id=str(user.user_id), reason=str(exc))
        detail = {"code": "INVALID_ACCESS_REQUEST", "message": str(exc)}
        raise HTTPException(status_code=400, detail=detail) from exc


CheckedRequest = Annotated[AccessRequest, Depends(_access_request)]


@router.get("/oauth/request")
async def describe_request(access: CheckedRequest, user: SessionUser) -> AccessRequestOut:
    """Vérifie une demande d'accès et dit quoi montrer à la personne."""
    return AccessRequestOut(
        client_host=access.client_host,
        redirect_host=access.redirect_host,
        username=user.username,
    )


@router.post("/oauth/request")
async def answer_request(
    decision: Decision, access: CheckedRequest, user: SessionUser
) -> DecisionOut:
    """Enregistre la réponse de la personne et rend l'adresse où la renvoyer."""
    log.info(
        "oauth.request_answered",
        user_id=str(user.user_id),
        client_id=access.client.client_id,
        approved=decision.approve,
    )
    if not decision.approve:
        return DecisionOut(redirect_to=refuse(access))
    return DecisionOut(redirect_to=await approve(access, user=user, pool=db_pool.pool))


@router.get("/oauth/apps")
async def list_connected_apps(user: SessionUser) -> list[ConnectedAppOut]:
    rows = await db_list_grants(user_id=user.user_id, pool=db_pool.pool)
    return [ConnectedAppOut(**row) for row in rows]


@router.delete("/oauth/apps/{app_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_connected_app(app_id: UUID, user: SessionUser) -> None:
    """Retire un accès : ses jetons cessent d'ouvrir le MCP aussitôt."""
    if not await db_delete_grant(app_id, user_id=user.user_id, pool=db_pool.pool):
        raise HTTPException(status_code=404, detail="unknown app")
    log.info("oauth.app_revoked", grant_id=str(app_id), user_id=str(user.user_id))
