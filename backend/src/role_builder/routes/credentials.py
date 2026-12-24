"""Endpoints REST pour la gestion des credentials (comptes réseaux sociaux).

Routes :
- GET  /api/credentials
- POST /api/credentials
- POST /api/credentials/{cred_id}/test
- PATCH /api/credentials/{cred_id}
- DELETE /api/credentials/{cred_id}

Tous protégés par ``Depends(get_current_user)``.
Un credential référence un secret cookies saisi via /api/secrets
(secret_id, type '*-cookies') : la plateforme est dérivée du type, les
cookies sont résolus par le SecretStore.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException

from role_builder.auth.dependencies import CurrentUser, get_current_user
from role_builder.db import db_pool
from role_builder.db_helpers import credentials as creds_helper
from role_builder.routes.secret_selection import resolve_selected_secret
from role_builder.schemas.credentials import (
    CreateCredentialRequest,
    TestCredentialResponse,
    UserCredentialOut,
)
from role_builder.schemas.rate_limit import SetRateLimit
from role_builder.schemas.user_secrets import cookies_platform
from role_builder.services import credentials_validator
from role_builder.services.secret_store import (
    get_secret_store as _get_secret_store,
)

router = APIRouter()
log = structlog.get_logger(__name__)


@router.get("/credentials", response_model=list[UserCredentialOut])
async def list_credentials_endpoint(
    platform: str | None = None,
    user: CurrentUser = Depends(get_current_user),
) -> list[UserCredentialOut]:
    """Retourne les credentials de l'utilisateur courant, filtrés par plateforme si fourni."""
    rows = await creds_helper.list_credentials(
        user_id=user.user_id,
        platform=platform,
        pool=db_pool.pool,
    )
    return [UserCredentialOut(**r) for r in rows]


@router.post("/credentials", response_model=UserCredentialOut, status_code=201)
async def create_credential_endpoint(
    request: CreateCredentialRequest,
    user: CurrentUser = Depends(get_current_user),
) -> UserCredentialOut:
    """Crée un nouveau credential après validation des cookies.

    Étapes :
    1. Résolution du secret sélectionné (existence, type cookies, valeur)
    2. Validation des cookies (format + contenu)
    3. Insertion des métadonnées en base (référence secret_id)
    4. Retour du DTO créé
    """
    secret, cookies_b64 = await resolve_selected_secret(
        secret_id=request.secret_id,
        user_id=user.user_id,
        expected_kind="cookies",
        pool=db_pool.pool,
    )
    platform = cookies_platform(secret["secret_type"])
    assert platform is not None  # garanti par expected_kind="cookies"

    result = await credentials_validator.validate_cookies(platform, cookies_b64)
    if not result["valid"]:
        raise HTTPException(
            status_code=400,
            detail=result["error"] or "invalid cookies",
        )

    now = datetime.now(UTC)
    inserted_id = await creds_helper.insert_user_credential(
        tenant_id=user.tenant_id,
        user_id=user.user_id,
        platform=platform,
        label=request.label,
        secret_id=request.secret_id,
        status="active",
        last_validated_at=now,
        expires_at=result.get("expires_at"),
        pool=db_pool.pool,
    )

    log.info(
        "credentials.created",
        credential_id=str(inserted_id),
        platform=platform,
        user_id=str(user.user_id),
    )

    row = await creds_helper.get_credential(
        inserted_id,
        user_id=user.user_id,
        pool=db_pool.pool,
    )
    if row is None:
        raise HTTPException(status_code=500, detail="failed to retrieve created credential")
    return UserCredentialOut(**row)


@router.post("/credentials/{cred_id}/test", response_model=TestCredentialResponse)
async def test_credential_endpoint(
    cred_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> TestCredentialResponse:
    """Revalide un credential existant en récupérant ses cookies depuis le vault."""
    cred = await creds_helper.get_credential(
        cred_id,
        user_id=user.user_id,
        pool=db_pool.pool,
    )
    if cred is None:
        raise HTTPException(status_code=404, detail="credential not found")

    cookies_b64 = None
    if cred.get("secret_id") is not None:
        cookies_b64 = await _get_secret_store().read_secret_by_id(
            secret_id=cred["secret_id"], user_id=user.user_id, pool=db_pool.pool
        )

    if not cookies_b64:
        await creds_helper.update_credential_status(
            cred_id,
            status="invalid",
            pool=db_pool.pool,
        )
        return TestCredentialResponse(
            status="invalid",
            last_validated_at=None,
            error="secret inaccessible (supprimé ou disparu du wallet)",
        )

    result = await credentials_validator.validate_cookies(cred["platform"], cookies_b64)

    new_status = "active" if result["valid"] else "invalid"
    now = datetime.now(UTC)
    await creds_helper.update_credential_status(
        cred_id,
        status=new_status,
        last_validated_at=now,
        pool=db_pool.pool,
    )

    log.info("credentials.tested", credential_id=str(cred_id), result=new_status)
    return TestCredentialResponse(
        status=new_status,
        last_validated_at=now,
        error=result.get("error"),
    )


@router.patch("/credentials/{cred_id}", response_model=UserCredentialOut)
async def set_rate_limit_endpoint(
    cred_id: UUID,
    request: SetRateLimit,
    user: CurrentUser = Depends(get_current_user),
) -> UserCredentialOut:
    """Règle le rythme d'un compte : recherches et téléchargements réunis."""
    found = await creds_helper.db_set_rate_limit(
        cred_id,
        user_id=user.user_id,
        jobs=request.rate_limit_jobs,
        period_s=request.rate_limit_period_s,
        pool=db_pool.pool,
    )
    row = await creds_helper.get_credential(cred_id, user_id=user.user_id, pool=db_pool.pool)
    if not found or row is None:
        raise HTTPException(status_code=404, detail="credential not found")
    return UserCredentialOut(**row)


@router.delete("/credentials/{cred_id}", status_code=204)
async def delete_credential_endpoint(
    cred_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> None:
    """Supprime un credential (le secret cookies référencé n'est pas touché)."""
    cred = await creds_helper.get_credential(
        cred_id,
        user_id=user.user_id,
        pool=db_pool.pool,
    )
    if cred is None:
        raise HTTPException(status_code=404, detail="credential not found")

    await creds_helper.delete_credential(cred_id, pool=db_pool.pool)
    log.info("credentials.deleted", credential_id=str(cred_id))
