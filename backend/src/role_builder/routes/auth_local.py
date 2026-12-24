"""Comptes locaux : inscription du premier admin et connexion.

- GET  /api/auth/bootstrap   → {"required": bool}
- POST /api/auth/bootstrap   → 201 + jeton, 409 si un compte existe déjà
- POST /api/auth/local-login → 200 + jeton, 401 si les identifiants sont faux,
  429 si trop d'essais attendent déjà pour cet identifiant

Tout répond 404 si ``settings.auth_local_enabled`` est false.
"""

from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from role_builder.auth import accounts, local_admin, login_throttle
from role_builder.config import settings
from role_builder.db import db_pool
from role_builder.db_helpers import users as db_users
from role_builder.db_helpers.users import Account

log = structlog.get_logger(__name__)


def _require_local_auth() -> None:
    # 404 plutôt que 401 : ne signale pas l'existence d'un mode désactivé.
    if not settings.auth_local_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)


router = APIRouter(dependencies=[Depends(_require_local_auth)])


class LocalLoginRequest(BaseModel):
    username: str = Field(max_length=254)
    password: str = Field(max_length=128)


class BootstrapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,31}$")
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    # Plafond : le hachage d'une saisie sans limite occuperait le serveur.
    password: str = Field(min_length=12, max_length=128)


class BootstrapStatus(BaseModel):
    required: bool


class LocalLoginResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int


def _token_response(account: Account) -> LocalLoginResponse:
    token, expires_in = local_admin.issue_token(account)
    return LocalLoginResponse(access_token=token, expires_in=expires_in)


@router.get("/auth/bootstrap", response_model=BootstrapStatus)
async def bootstrap_status() -> BootstrapStatus:
    """Dit si le premier compte reste à créer."""
    return BootstrapStatus(required=not await db_users.has_account(pool=db_pool.pool))


@router.post(
    "/auth/bootstrap",
    response_model=LocalLoginResponse,
    status_code=status.HTTP_201_CREATED,
)
async def bootstrap(body: BootstrapRequest) -> LocalLoginResponse:
    """Crée le premier compte, admin de l'instance."""
    account = await accounts.register_first_admin(
        username=body.username, email=body.email, password=body.password, pool=db_pool.pool
    )
    if account is None:
        log.warning("users.bootstrap_refused")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="an account already exists"
        )
    log.info("users.first_admin_created", user_id=str(account.id))
    return _token_response(account)


@router.post("/auth/local-login", response_model=LocalLoginResponse)
async def local_login(body: LocalLoginRequest) -> LocalLoginResponse:
    """Valide identifiant et mot de passe, et retourne un JWT local."""
    try:
        async with login_throttle.attempt(body.username):
            account = await accounts.authenticate(body.username, body.password, pool=db_pool.pool)
            if account is None:
                login_throttle.record_failure(body.username)
            else:
                login_throttle.record_success(body.username)
    except login_throttle.TooManyAttemptsError as exc:
        log.warning("local_admin.login_throttled", username=body.username)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="too many attempts"
        ) from exc
    if account is None:
        log.warning("local_admin.login_failed", username=body.username)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
    log.info("local_admin.login_succeeded", username=account.username)
    return _token_response(account)
