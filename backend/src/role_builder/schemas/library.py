"""Vidéos d'une personne, rangées par producteur, et leurs textes lus par blocs."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

# `web` : fichier vidéo désigné par son lien direct, sur un site quelconque.
PlatformName = Literal["youtube", "instagram", "tiktok", "web"]
# `expired` : transcrite, mais le texte a dépassé sa durée de conservation.
LibraryStatus = Literal["in_progress", "succeeded", "failed", "expired", "duplicate"]


class ListedVideo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # À donner à roles__get_results. None : lien dont aucune vidéo n'est encore connue.
    key: UUID | None
    url: str
    title: str | None
    # Approchée tant que la vidéo n'est pas téléchargée ; None si la plateforme la tait.
    published_at: datetime | None
    status: LibraryStatus
    error: str | None
    # Clé de la vidéo gardée à la place d'un doublon ; None si son travail a été purgé.
    duplicate_of: UUID | None = None


class PlatformVideos(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: PlatformName
    videos: list[ListedVideo]


class CreatorVideos(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # None : ni la plateforme ni l'adresse n'ont nommé le producteur.
    creator: str | None
    platforms: list[PlatformVideos]


class VideoPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Toutes pages confondues, pour les filtres demandés.
    counts: dict[LibraryStatus, int]
    next_cursor: str | None
    creators: list[CreatorVideos]


class VideoText(BaseModel):
    """Une vidéo demandée ; `text` seulement si `succeeded`."""

    model_config = ConfigDict(extra="forbid")

    key: UUID
    # `unknown` : clé inexistante ou vidéo de quelqu'un d'autre, sans les distinguer.
    status: LibraryStatus | Literal["unknown"]
    error: str | None = None
    duplicate_of: UUID | None = None
    creator: str | None = None
    platform: PlatformName | None = None
    url: str | None = None
    title: str | None = None
    published_at: datetime | None = None
    # Légende ou description complète ; donnée même quand il n'y a pas de texte à lire.
    caption: str | None = None
    language: str | None = None
    text: str | None = None
    expires_at: datetime | None = None


class TextBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    next_offset: int | None
    videos: list[VideoText]
