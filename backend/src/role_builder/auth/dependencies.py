"""FastAPI dependencies pour l'auth (Keycloak OIDC + comptes locaux).

Expose ``get_current_user`` (session seule) et ``get_api_caller`` (session ou clé
d'API), qui valident le Bearer et renvoient un ``CurrentUser``. Trois modes de session :

1. ``settings.disable_auth=True`` → bypass total (tests/dev), retourne un user fixe.
2. JWT issuer ``"agflow-roles-local-admin"`` → validation HS256 locale, puis
   relecture du compte en base. Activé via ``settings.auth_local_enabled``.
3. JWT Keycloak (RS256, JWKS) → validation OIDC standard.

Le dispatcher inspecte le claim ``iss`` SANS valider la signature pour choisir
la bonne méthode, puis valide proprement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status

from role_builder.auth import local_admin
from role_builder.auth.accounts import FIRST_ADMIN_ID
from role_builder.auth.api_keys import hash_key, is_api_key
from role_builder.auth.keycloak import InvalidTokenError, KeycloakValidator
from role_builder.config import TENANT_ID_DEFAULT, settings
from role_builder.db import db_pool
from role_builder.db_helpers.api_keys import db_get_owner
from role_builder.db_helpers.oauth import db_get_grant_owner
from role_builder.db_helpers.users import get_account_by_session
from role_builder.oauth.address import mcp_address, public_origin
from role_builder.oauth.tokens import is_access_token


@dataclass
class CurrentUser:
    """Représente l'utilisateur authentifié pour la requête courante."""

    user_id: UUID
    username: str
    email: str | None
    tenant_id: UUID
    raw_token: dict[str, Any] = field(default_factory=dict)
    # Faux par défaut : aucun rôle Keycloak n'est lu, ces comptes ne sont donc pas admin.
    is_admin: bool = False


_validator: KeycloakValidator | None = None


def _get_validator() -> KeycloakValidator:
    """Singleton validator construit à la première utilisation."""
    global _validator
    if _validator is None:
        _validator = KeycloakValidator(
            issuer_url=settings.keycloak_issuer_url,
            audience=settings.keycloak_audience or settings.keycloak_client_id,
        )
    return _validator


def _disabled_user() -> CurrentUser:
    """User stub du mode ``disable_auth``."""
    return CurrentUser(
        user_id=FIRST_ADMIN_ID,
        username="dev-disabled-auth",
        email=None,
        tenant_id=TENANT_ID_DEFAULT,
        raw_token={},
        is_admin=True,
    )


def _claims_to_user(claims: dict[str, Any]) -> CurrentUser:
    # Le `sub` d'un token valide n'est pas toujours un UUID (identity broker,
    # certains service-accounts) : un sub non-UUID doit donner 401, pas 500
    # (BUG-40).
    try:
        user_id = UUID(claims["sub"])
    except (ValueError, KeyError, TypeError) as exc:
        raise InvalidTokenError(f"unsupported subject format: {claims.get('sub')!r}") from exc
    return CurrentUser(
        user_id=user_id,
        username=claims.get("preferred_username", ""),
        email=claims.get("email"),
        tenant_id=TENANT_ID_DEFAULT,
        raw_token=claims,
    )


async def _resolve_local_user(token: str) -> CurrentUser:
    """Compte d'un jeton local, relu en base à CHAQUE requête.

    La signature seule ne suffit pas : un compte purgé garderait l'accès
    jusqu'à l'expiration de son jeton.
    """
    try:
        claims = local_admin.verify_token(token)
        ids = UUID(claims["sub"]), UUID(claims["sid"])
    except (local_admin.LocalAdminAuthError, ValueError, TypeError, AttributeError) as exc:
        raise InvalidTokenError("invalid local token") from exc
    account = await get_account_by_session(*ids, pool=db_pool.pool)
    if account is None:
        raise InvalidTokenError("unknown account")
    return CurrentUser(
        user_id=account.id,
        username=account.username,
        email=None,
        tenant_id=account.tenant_id,
        raw_token=claims,
        is_admin=account.role == "admin",
    )


async def _resolve_user(token: str) -> CurrentUser:
    """Compte local (HS256) ou Keycloak (RS256) selon le claim ``iss``."""
    if settings.auth_local_enabled and local_admin.is_local_admin_token(token):
        return await _resolve_local_user(token)
    return _claims_to_user(await _get_validator().validate(token))


async def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
) -> CurrentUser:
    """FastAPI dep : valide le Bearer token et retourne le `CurrentUser`."""
    if settings.disable_auth:
        return _disabled_user()

    token = _bearer_token(authorization)
    # Refus explicite : une clé n'ouvre que les routes qui passent par
    # `get_api_caller`, jamais les secrets, les comptes ni la gestion des clés.
    if is_api_key(token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="API keys are not accepted here"
        )
    # Un jeton OAuth n'ouvre que le MCP, par `get_mcp_caller`.
    if is_access_token(token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="OAuth tokens are only accepted by /mcp"
        )
    try:
        return await _resolve_user(token)
    except InvalidTokenError as exc:
        raise _unauthorized(f"Invalid token: {exc}") from exc


async def get_admin(user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
    """FastAPI dep des réglages du serveur : session d'un admin."""
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="admin only")
    return user


async def get_api_caller(
    authorization: Annotated[str | None, Header()] = None,
) -> CurrentUser:
    """FastAPI dep des routes ouvertes aux programmes : clé d'API ou session."""
    if settings.disable_auth:
        return _disabled_user()

    token = _bearer_token(authorization)
    if not is_api_key(token):
        return await get_current_user(authorization)
    owner = await db_get_owner(hash_key(token), pool=db_pool.pool)
    if owner is None:
        raise _unauthorized("Unknown API key")
    return CurrentUser(
        user_id=owner["user_id"],
        username=owner["username"],
        email=None,
        tenant_id=owner["tenant_id"],
    )


async def get_mcp_caller(authorization: str | None) -> CurrentUser:
    """Appelant du MCP : jeton OAuth de Claude, clé d'API ou session."""
    if settings.disable_auth:
        return _disabled_user()

    token = _bearer_token(authorization)
    if not is_access_token(token):
        return await get_api_caller(authorization)
    origin = public_origin()
    owner = origin and await db_get_grant_owner(
        hash_key(token), resource=mcp_address(origin), pool=db_pool.pool
    )
    if not owner:
        raise _unauthorized("Unknown or expired access token")
    return CurrentUser(
        user_id=owner["user_id"],
        username=owner["username"],
        email=None,
        tenant_id=owner["tenant_id"],
    )


def _bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise _unauthorized("Missing Bearer token")
    return authorization[len("Bearer ") :]


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def authenticate_websocket(token: str | None) -> CurrentUser:
    """Valide un access token passé en query param ``?token=`` au handshake WS.

    Les WebSockets ne supportent pas les headers custom au handshake côté
    navigateur — on passe donc le bearer dans l'URL (chiffré en TLS prod).

    - Si ``settings.disable_auth=True`` → renvoie le user stub.
    - Token absent ou invalide → lève ``InvalidTokenError``.

    L'appelant (``routes.websocket``) doit appeler cette fonction AVANT
    ``ws.accept()`` et fermer la WS avec close code 1008 (Policy Violation)
    en cas d'échec.
    """
    if settings.disable_auth:
        return _disabled_user()

    if not token:
        raise InvalidTokenError("missing token")

    return await _resolve_user(token)
