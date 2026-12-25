"""Ne télécharge qu'une fois la même vidéo publiée sur plusieurs réseaux.

Réconciliation rejouée avant chaque téléchargement, et non décision prise une fois : une
vidéo peut échouer, être mise en pause ou relancée après que sa jumelle a été écartée.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import asyncpg
import structlog

from role_builder.db_helpers.job_resume import db_close_finished_pause
from role_builder.db_helpers.twins import (
    db_list_twin_candidates,
    db_lock_requests,
    db_mark_duplicates,
    db_reopen_duplicates,
)
from role_builder.services.result_retention import retention_cutoff
from role_builder.twins import Post, group_twins

log = structlog.get_logger(__name__)

_WITH_AUDIO = {"audio_ready", "queued_transcription", "transcribing"}


@dataclass
class Decisions:
    # Doublon → vidéo gardée à sa place.
    duplicates: dict[UUID, UUID] = field(default_factory=dict)
    reopened: list[UUID] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.duplicates or self.reopened)


async def settle_twins(*, pool: asyncpg.Pool) -> None:
    """Marque les doublons et rouvre ceux dont l'original n'a rien donné."""
    not_before = retention_cutoff(datetime.now(UTC))
    videos = await db_list_twin_candidates(not_before=not_before, conn=pool)
    if not _decide(videos):
        return
    async with pool.acquire() as conn, conn.transaction():
        await db_lock_requests(sorted({video["user_id"] for video in videos}), conn=conn)
        # Relu sous verrou : une pause ou une relance a pu passer entre-temps.
        decisions = _decide(await db_list_twin_candidates(not_before=not_before, conn=conn))
        await db_reopen_duplicates(decisions.reopened, conn=conn)
        await db_mark_duplicates(decisions.duplicates, conn=conn)
        for item_id in decisions.duplicates:
            await db_close_finished_pause(item_id, conn=conn)
    log.info(
        "twins.settled",
        duplicates=len(decisions.duplicates),
        reopened=len(decisions.reopened),
    )


def _decide(videos: list[dict[str, Any]]) -> Decisions:
    decisions = Decisions()
    by_creator: dict[tuple[UUID, str], list[dict[str, Any]]] = defaultdict(list)
    for video in videos:
        by_creator[video["user_id"], video["creator"]].append(video)
    for same_creator in by_creator.values():
        by_id = {video["id"]: video for video in same_creator}
        for group in group_twins([_post(video) for video in same_creator]):
            _decide_group([by_id[key] for key in group], decisions)
    return decisions


def _post(video: dict[str, Any]) -> Post:
    return Post(
        key=video["id"],
        platform=video["platform"],
        title=video["title"],
        published_at=video["published_at"],
        duration_s=video["duration_s"],
    )


def _decide_group(group: list[dict[str, Any]], decisions: Decisions) -> None:
    kept = next((v for v in group if v["has_text"]), None) or next(
        (v for v in group if v["status"] in _WITH_AUDIO or (v["downloading"] and not v["paused"])),
        None,
    )
    if kept is not None:
        replaced = {"pending_download", "failed", "duplicate"}
    else:
        # Rien d'obtenu : celles qui attendent restent toutes en file. La première prise
        # écartera les autres, et les réseaux avancent ainsi en parallèle.
        kept = next(
            (v for v in group if v["status"] == "pending_download" and not v["paused"]), None
        ) or _next_to_try(group, decisions)
        replaced = {"failed", "duplicate"}
    if kept is None:
        return
    for video in group:
        if (
            video is not kept
            and video["status"] in replaced
            and not video["downloading"]
            and video["duplicate_of"] != kept["id"]
        ):
            decisions.duplicates[video["id"]] = kept["id"]


def _next_to_try(
    group: list[dict[str, Any]], decisions: Decisions
) -> dict[str, Any] | None:
    """Doublon à rouvrir parce que son original a échoué ou est en pause."""
    stuck = {v["id"] for v in group if v["status"] in ("failed", "pending_download")}
    for video in group:
        # `error` : déjà essayée sans succès, la reprendre tournerait en rond.
        if (
            video["status"] == "duplicate"
            and video["error"] is None
            and not video["paused"]
            and video["duplicate_of"] in stuck
        ):
            decisions.reopened.append(video["id"])
            return video
    return None
