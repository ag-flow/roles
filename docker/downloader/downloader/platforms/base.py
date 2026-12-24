"""Ce qui distingue une plateforme d'une autre aux yeux du téléchargeur."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Platform:
    """Réglages d'une plateforme ; le lancement de yt-dlp, lui, est commun."""

    # Domaines acceptés, sous-domaines compris.
    hosts: tuple[str, ...]
    # Extracteurs yt-dlp autorisés. Sans cette liste, l'extracteur générique
    # suivrait une redirection vers n'importe quelle adresse, réseau interne compris.
    extractors: str
    # Champs de yt-dlp qui nomment le compte auteur, du plus sûr au moins sûr.
    creator_fields: tuple[str, ...]
    # Sélection du format sonore (option -f de yt-dlp).
    audio_format: str = "ba/b"
    # Options yt-dlp propres à la liste des vidéos d'une chaîne.
    listing_options: tuple[str, ...] = ()
    # Faux si la liste d'une chaîne ne donne qu'un extrait de la description.
    listed_captions_complete: bool = True
