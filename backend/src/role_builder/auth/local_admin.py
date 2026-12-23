"""Jetons des comptes locaux — JWT HS256 émis et validés ici, sans OIDC.

Ils cohabitent avec les JWT Keycloak : ``auth.dependencies`` choisit la
validation selon le claim ``iss``. Activé par ``settings.auth_local_enabled``.
"""

from __future__ import annotations

import time
from typing import Any

import jwt

from role_builder.config import settings
from role_builder.db_helpers.users import Account

ISSUER = "agflow-roles-local-admin"


class LocalAdminAuthError(Exception):
    """Jeton local invalide."""


def issue_token(account: Account) -> tuple[str, int]:
    """Émet le jeton d'un compte. Retourne (token, expires_in_seconds)."""
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "sub": str(account.id),
        "sid": str(account.session_id),
        "preferred_username": account.username,
        "iat": now,
        "exp": now + settings.local_admin_token_ttl_s,
    }
    token = jwt.encode(payload, settings.local_admin_secret, algorithm="HS256")
    return token, settings.local_admin_token_ttl_s


def is_local_admin_token(token: str) -> bool:
    """Inspecte le claim ``iss`` SANS valider la signature.

    Permet au dispatcher de choisir la méthode de validation (HS256 local ou
    RS256 Keycloak) avant de tomber sur une erreur de signature.
    """
    try:
        unverified = jwt.decode(token, options={"verify_signature": False})
    except jwt.InvalidTokenError:
        return False
    return unverified.get("iss") == ISSUER


def verify_token(token: str) -> dict[str, Any]:
    """Valide signature, expiration et émetteur. Retourne les claims."""
    try:
        return jwt.decode(
            token,
            settings.local_admin_secret,
            algorithms=["HS256"],
            issuer=ISSUER,
            options={"require": ["exp", "iat", "iss", "sub", "sid"]},
        )
    except jwt.InvalidTokenError as exc:
        raise LocalAdminAuthError(f"invalid local token: {exc}") from exc
