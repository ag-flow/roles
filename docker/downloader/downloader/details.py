"""Ce que yt-dlp sait d'une vidéo, au-delà de son fichier."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from downloader.platforms.base import Platform


def describe(entry: dict[str, Any], platform: Platform) -> dict[str, Any]:
    """Légende, date et producteur, d'après la page de la vidéo ou la liste de sa chaîne."""
    # Un extrait passerait pour la description entière : mieux vaut attendre la page.
    excerpt = entry.get("_type") == "url" and not platform.listed_captions_complete
    return {
        "caption": None if excerpt else entry.get("description") or None,
        "published_at": _published_at(entry),
        "creator": next(filter(None, map(entry.get, platform.creator_fields)), None),
    }


def _published_at(entry: dict[str, Any]) -> str | None:
    if entry.get("timestamp") is not None:
        return datetime.fromtimestamp(entry["timestamp"], UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    upload_date = entry.get("upload_date")
    if not upload_date or len(upload_date) != 8:
        return None
    return f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}T00:00:00Z"
