"""Nom du producteur d'une vidéo, écrit de la même façon pour toutes les plateformes."""

from __future__ import annotations

from urllib.parse import unquote, urlparse

# Premiers mots d'une adresse Instagram qui ne sont pas un compte.
_INSTAGRAM_PAGES = {
    "p", "reel", "reels", "tv", "share", "stories", "explore", "accounts", "direct",
}  # fmt: skip


def normalize_creator(name: str | None) -> str | None:
    """C'est cette écriture commune qui réunit les vidéos d'un même producteur."""
    cleaned = (name or "").strip().lstrip("@").lower()
    # Une adresse peut cacher un caractère nul (%00), que PostgreSQL refuse.
    return cleaned if cleaned and cleaned.isprintable() else None


def creator_from_url(platform: str, url: str) -> str | None:
    """Compte nommé par l'adresse ; None si elle ne le dit pas."""
    if platform == "web":
        return None
    # Décodé : un navigateur copie `@Cl%C3%A9a`, la plateforme répond `@Cléa`.
    first = unquote(urlparse(url).path.lstrip("/").split("/")[0])
    if platform == "instagram":
        return None if first.lower() in _INSTAGRAM_PAGES else normalize_creator(first)
    return normalize_creator(first) if first.startswith("@") else None
