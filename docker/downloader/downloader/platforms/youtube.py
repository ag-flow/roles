"""YouTube : vidéos, shorts, chaînes et playlists."""

from __future__ import annotations

from downloader.platforms.base import Platform

PLATFORM = Platform(
    hosts=("youtube.com", "youtu.be"),
    extractors="youtube.*",
    # Une vidéo listée depuis sa chaîne ne nomme son auteur qu'au titre de la liste ; dans
    # une playlist, ce titre nomme quelqu'un d'autre : il ne vient qu'en dernier.
    creator_fields=("uploader_id", "channel_id", "playlist_uploader_id"),
    # Sans elle, la liste ne porte aucune date. Déduites de « il y a 3 jours », elles
    # suffisent à ranger les vidéos ; YouTube n'en donne pas pour les Shorts.
    listing_options=("--extractor-args", "youtubetab:approximate_date"),
    listed_captions_complete=False,
)
