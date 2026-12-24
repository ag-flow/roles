"""Clés d'API personnelles : fabrication et empreinte."""

from __future__ import annotations

import hashlib
import secrets

# Préfixe fixe : il distingue une clé d'un jeton de session sans la décoder, et
# rend une clé publiée par erreur repérable par les outils de détection.
KEY_PREFIX = "roles_"
VISIBLE_LENGTH = len(KEY_PREFIX) + 6


def generate_key() -> str:
    """Nouvelle clé, 256 bits d'aléa."""
    return KEY_PREFIX + secrets.token_urlsafe(32)


def is_api_key(token: str) -> bool:
    return token.startswith(KEY_PREFIX)


def hash_key(key: str) -> str:
    """Empreinte stockée.

    SHA-256 sans sel ni étirement, contrairement à un mot de passe : 256 bits
    d'aléa ne se devinent pas, et la clé se vérifie à chaque requête.
    """
    return hashlib.sha256(key.encode()).hexdigest()
