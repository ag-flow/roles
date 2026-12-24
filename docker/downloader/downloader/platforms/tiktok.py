"""TikTok : vidéos et comptes."""

from __future__ import annotations

from downloader.platforms.base import Platform

PLATFORM = Platform(
    hosts=("tiktok.com",),
    extractors=r"tiktok.*,vm\.tiktok",
    creator_fields=("uploader",),
    # La piste « audio » seule est le morceau associé à la vidéo, qui peut ne pas
    # être sa voix : on prend un format vidéo sonore, et on en extrait le son.
    audio_format="b[acodec!=none][vcodec!=none]/b/ba",
)
