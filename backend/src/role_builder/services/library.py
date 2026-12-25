"""Consultation : la liste des vidéos d'une personne, puis leurs textes par blocs."""

from __future__ import annotations

from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime, timedelta
from itertools import groupby
from typing import Any
from uuid import UUID

import asyncpg
from pydantic import TypeAdapter

from role_builder.config import settings
from role_builder.creators import normalize_creator
from role_builder.db_helpers.library import Place, db_list_library, db_read_library
from role_builder.schemas.library import (
    CreatorVideos,
    LibraryStatus,
    ListedVideo,
    PlatformName,
    PlatformVideos,
    TextBlock,
    VideoPage,
    VideoText,
)
from role_builder.services.acquisition.errors import AcquisitionError
from role_builder.services.result_retention import retention_cutoff

LIST_PAGE = 100
TEXT_BLOCK = 10
# Le bloc s'arrête avant : au-delà, il remplirait à lui seul la mémoire de travail de
# l'agent qui lit, ou serait coupé par son client.
MAX_BLOCK_CHARS = 60_000
# Rendu pour toute vidéo de la personne, qu'elle ait ou non un texte.
_KNOWN = (
    "status", "error", "duplicate_of", "creator", "platform", "url", "title", "caption",
)  # fmt: skip
_PLACE: TypeAdapter[Place] = TypeAdapter(Place)


async def list_videos(
    *,
    user_id: UUID,
    creator: str | None,
    platform: PlatformName | None,
    status: LibraryStatus | None,
    cursor: str | None,
    now: datetime,
    pool: asyncpg.Pool,
) -> VideoPage:
    rows, counts = await db_list_library(
        user_id=user_id,
        not_before=retention_cutoff(now),
        creator=normalize_creator(creator),
        platform=platform,
        status=status,
        # Une de plus que la page : sa présence dit qu'il y a une suite.
        limit=LIST_PAGE + 1,
        after=_place(cursor) if cursor else None,
        pool=pool,
    )
    more = len(rows) > LIST_PAGE
    return VideoPage(
        counts=counts,
        next_cursor=_cursor(rows[LIST_PAGE - 1]["place"]) if more else None,
        creators=_by_creator(rows[:LIST_PAGE]),
    )


def _cursor(place: Place) -> str:
    return urlsafe_b64encode(_PLACE.dump_json(tuple(place))).decode()


def _place(cursor: str) -> Place:
    try:
        return _PLACE.validate_json(urlsafe_b64decode(cursor))
    except ValueError as exc:
        raise AcquisitionError("INVALID_CURSOR", "cursor must come from the previous page") from exc


def _by_creator(rows: list[dict[str, Any]]) -> list[CreatorVideos]:
    return [
        CreatorVideos(
            creator=creator,
            platforms=[
                PlatformVideos(platform=platform, videos=[_listed(row) for row in videos])
                for platform, videos in groupby(group, key=lambda row: row["platform"])
            ],
        )
        for creator, group in groupby(rows, key=lambda row: row["creator"])
    ]


def _listed(row: dict[str, Any]) -> ListedVideo:
    shown = {**row, "published_at": row["shown_at"]}
    return ListedVideo(**{name: shown[name] for name in ListedVideo.model_fields})


async def read_texts(
    keys: list[UUID],
    *,
    user_id: UUID,
    timestamps: bool,
    offset: int,
    now: datetime,
    pool: asyncpg.Pool,
) -> TextBlock:
    """Les textes demandés, dans l'ordre des clés ; une clé sans texte garde sa place."""
    wanted = list(dict.fromkeys(keys))
    block = wanted[offset : offset + TEXT_BLOCK]
    rows = await db_read_library(
        block, user_id=user_id, not_before=retention_cutoff(now), pool=pool
    )
    videos: list[VideoText] = []
    size = 0
    for key in block:
        video = _text(key, rows.get(key), timestamps=timestamps)
        size += len(video.model_dump_json())
        if videos and size > MAX_BLOCK_CHARS:
            break
        videos.append(video)
    end = offset + len(videos)
    return TextBlock(next_offset=end if end < len(wanted) else None, videos=videos)


def _text(key: UUID, row: dict[str, Any] | None, *, timestamps: bool) -> VideoText:
    if row is None:
        return VideoText(key=key, status="unknown")
    known = {name: row[name] for name in _KNOWN} | {"published_at": row["shown_at"]}
    content = row["content"]
    if content is None:
        return VideoText(key=key, **known)
    return VideoText(
        key=key,
        **known,
        language=content.get("language") or None,
        text=_timed(content["segments"])
        if timestamps
        else " ".join(segment["text"].strip() for segment in content["segments"]),
        expires_at=row["created_at"] + timedelta(days=settings.result_retention_days),
    )


def _timed(segments: list[dict[str, Any]]) -> str:
    # En lignes et non en objets : le MCP met chaque champ d'un objet sur sa propre ligne,
    # ce qui ferait déborder le bloc.
    return "\n".join(
        f"[{timedelta(seconds=int(segment['start']))}] {segment['text'].strip()}"
        for segment in segments
    )
