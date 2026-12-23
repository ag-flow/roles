"""Plateformes prises en charge, une par module."""

from __future__ import annotations

from downloader.platforms import instagram, tiktok, youtube
from downloader.platforms.base import Platform

PLATFORMS: dict[str, Platform] = {
    "youtube": youtube.PLATFORM,
    "instagram": instagram.PLATFORM,
    "tiktok": tiktok.PLATFORM,
}
