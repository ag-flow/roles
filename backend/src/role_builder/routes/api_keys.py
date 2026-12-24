"""Clés d'API personnelles : création, liste, suppression.

Réservé à la session de l'écran : une clé ne doit pas pouvoir en fabriquer
d'autres, sinon la supprimer ne couperait plus l'accès.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, status

from role_builder.auth.api_keys import VISIBLE_LENGTH, generate_key, hash_key
from role_builder.auth.dependencies import CurrentUser, get_current_user
from role_builder.db import db_pool
from role_builder.db_helpers.api_keys import db_delete_key, db_insert_key, db_list_keys
from role_builder.schemas.api_keys import ApiKeyOut, CreateApiKeyRequest, CreatedApiKey

router = APIRouter()
log = structlog.get_logger(__name__)

SessionUser = Annotated[CurrentUser, Depends(get_current_user)]


@router.get("/api-keys")
async def list_api_keys(user: SessionUser) -> list[ApiKeyOut]:
    """Clés de la personne connectée, sans leur valeur."""
    rows = await db_list_keys(user_id=user.user_id, pool=db_pool.pool)
    return [ApiKeyOut(**row) for row in rows]


@router.post("/api-keys", status_code=status.HTTP_201_CREATED)
async def create_api_key(request: CreateApiKeyRequest, user: SessionUser) -> CreatedApiKey:
    """Crée une clé et la rend, pour la seule et unique fois."""
    key = generate_key()
    row = await db_insert_key(
        tenant_id=user.tenant_id,
        user_id=user.user_id,
        username=user.username,
        name=request.name,
        prefix=key[:VISIBLE_LENGTH],
        key_hash=hash_key(key),
        pool=db_pool.pool,
    )
    log.info("api_key.created", key_id=str(row["id"]), user_id=str(user.user_id))
    return CreatedApiKey(**row, key=key)


@router.delete("/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_api_key(key_id: UUID, user: SessionUser) -> None:
    """Supprime une clé : elle cesse d'ouvrir l'accès aussitôt."""
    if not await db_delete_key(key_id, user_id=user.user_id, pool=db_pool.pool):
        raise HTTPException(status_code=404, detail="unknown API key")
    log.info("api_key.deleted", key_id=str(key_id), user_id=str(user.user_id))
