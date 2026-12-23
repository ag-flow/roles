"""Ce qui distingue une plateforme d'une autre aux yeux du téléchargeur."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


def _always_listable(_url: str) -> str | None:
    return None


@dataclass(frozen=True)
class Platform:
    """Réglages d'une plateforme ; le lancement de yt-dlp, lui, est commun."""

    # Domaines acceptés, sous-domaines compris.
    hosts: tuple[str, ...]
    # Extracteurs yt-dlp autorisés. Sans cette liste, l'extracteur générique
    # suivrait une redirection vers n'importe quelle adresse, réseau interne compris.
    extractors: str
    # Sélection du format sonore (option -f de yt-dlp).
    audio_format: str = "ba/b"
    # Raison pour laquelle cette adresse ne peut pas être énumérée, sinon None.
    list_refusal: Callable[[str], str | None] = _always_listable
