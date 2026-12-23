"""YouTube : vidéos, shorts, chaînes et playlists."""

from __future__ import annotations

from downloader.platforms.base import Platform

PLATFORM = Platform(hosts=("youtube.com", "youtu.be"), extractors="youtube.*")
