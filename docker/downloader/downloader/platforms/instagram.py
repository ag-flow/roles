"""Instagram : publications et Reels ; un compte est listé par `instagram_account`."""

from __future__ import annotations

from downloader.platforms.base import Platform

PLATFORM = Platform(
    hosts=("instagram.com",), extractors="instagram.*", creator_fields=("channel",)
)
