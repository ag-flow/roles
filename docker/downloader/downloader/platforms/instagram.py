"""Instagram : publications et Reels, par leur lien."""

from __future__ import annotations

from urllib.parse import urlparse

from downloader.platforms.base import Platform

_POST_SEGMENTS = {"p", "reel", "reels", "tv", "share"}


def _list_refusal(url: str) -> str | None:
    """Un compte est refusé d'emblée : yt-dlp déclare cet extracteur en panne."""
    segments = [s for s in urlparse(url).path.split("/") if s]
    is_post = any(
        segment in _POST_SEGMENTS and index + 1 < len(segments)
        for index, segment in enumerate(segments)
    )
    if is_post:
        return None
    return "Instagram : seul le lien d'une vidéo est accepté, pas celui d'un compte"


PLATFORM = Platform(hosts=("instagram.com",), extractors="instagram.*", list_refusal=_list_refusal)
