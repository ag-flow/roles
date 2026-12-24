"""YouTube : vidéos, shorts, chaînes et playlists."""

from __future__ import annotations

from downloader.platforms.base import Platform

PLATFORM = Platform(
    hosts=("youtube.com", "youtu.be"),
    extractors="youtube.*",
    # Sans elle, la liste ne porte aucune date. Déduites de « il y a 3 jours », elles
    # suffisent à ranger les vidéos ; YouTube n'en donne pas pour les Shorts.
    listing_options=("--extractor-args", "youtubetab:approximate_date"),
)
