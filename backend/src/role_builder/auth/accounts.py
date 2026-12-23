"""Comptes locaux : premier admin, vérification du mot de passe, purge.

Applique « STANDARD — Gestion des utilisateurs » (docflow `globals`) : aucun
compte par défaut, le premier inscrit devient admin.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from uuid import UUID

import asyncpg
import structlog
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from role_builder.config import TENANT_ID_DEFAULT, settings
from role_builder.db_helpers import users as db_users
from role_builder.db_helpers.users import Account

log = structlog.get_logger(__name__)

# Id fixe du premier admin, le même que celui de l'ancien admin du .env et du
# mode DISABLE_AUTH : les données déjà créées sous cet id lui restent visibles.
FIRST_ADMIN_ID = UUID("00000000-0000-0000-0000-000000000001")

_MIN_SECRET_LENGTH = 32

_hasher = PasswordHasher()
# Vérifiée quand l'identifiant n'existe pas : sans elle, une réponse plus rapide
# révélerait quels identifiants existent.
_DUMMY_HASH = _hasher.hash("identifiant inconnu")


def check_configuration() -> None:
    """Refuse de démarrer si la connexion locale est active sans ses secrets."""
    if settings.disable_auth or not settings.auth_local_enabled:
        return
    secrets = {
        "LOCAL_ADMIN_SECRET": settings.local_admin_secret,
        "EMAIL_HASH_KEY": settings.email_hash_key.get_secret_value(),
    }
    for name, value in secrets.items():
        if len(value) < _MIN_SECRET_LENGTH:
            raise RuntimeError(
                f"{name} absente ou trop courte ({_MIN_SECRET_LENGTH} caractères minimum), "
                "à générer avec : openssl rand -hex 32"
            )


def hash_email(email: str) -> str:
    """HMAC et non SHA nu : une empreinte sans clef se renverse par dictionnaire."""
    key = settings.email_hash_key.get_secret_value().encode()
    return hmac.new(key, email.strip().lower().encode(), hashlib.sha256).hexdigest()


def _password_matches(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


async def register_first_admin(
    *, username: str, email: str, password: str, pool: asyncpg.Pool
) -> Account | None:
    """Crée le premier compte, admin. None si un compte existe déjà."""
    # Avant le calcul du hachage, volontairement coûteux : la route reste
    # publique, et ne doit pas servir à charger le serveur.
    if await db_users.has_account(pool=pool):
        return None
    # Dans un thread : argon2 occupe le processeur et bloquerait la boucle.
    password_hash = await asyncio.to_thread(_hasher.hash, password)
    return await db_users.insert_first_admin(
        account_id=FIRST_ADMIN_ID,
        tenant_id=TENANT_ID_DEFAULT,
        username=username,
        email_hash=hash_email(email),
        password_hash=password_hash,
        pool=pool,
    )


async def authenticate(username: str, password: str, *, pool: asyncpg.Pool) -> Account | None:
    """Compte correspondant à ces identifiants, ou None."""
    account = await db_users.get_account_by_username(
        username, tenant_id=TENANT_ID_DEFAULT, pool=pool
    )
    password_hash = account.password_hash if account else _DUMMY_HASH
    matches = await asyncio.to_thread(_password_matches, password_hash, password)
    return account if matches else None


async def apply_prune(value: str, *, pool: asyncpg.Pool) -> int | None:
    """Vide les comptes à la demande de PRUNE_USERS, une fois par valeur.

    Écart VOLONTAIRE avec le standard, où l'application remet le drapeau à
    `false` dans le .env : sous Komodo ses paramètres sont hors de sa portée.
    Elle retient donc la valeur déjà appliquée, ce qui garde la purge unique.
    """
    requested = value.strip().lower()
    if requested in ("", "false"):
        await db_users.forget_prune(pool=pool)
        return None
    count = await db_users.prune_once(requested, pool=pool)
    if count is None:
        log.info("users.prune_already_applied")
    else:
        log.warning("users.pruned", count=count)
    return count
