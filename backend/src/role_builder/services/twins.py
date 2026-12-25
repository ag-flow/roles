"""Ne télécharge qu'une fois la même vidéo publiée sur plusieurs réseaux.

Réconciliation rejouée avant chaque téléchargement, et non décision prise une fois : une
vidéo peut échouer, être mise en pause ou relancée après que sa jumelle a été écartée.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import asyncpg
import structlog

from role_builder.db_helpers.job_resume import db_close_finished_pause
from role_builder.db_helpers.twins import (
    db_give_up,
    db_list_twin_candidates,
    db_lock_requests,
    db_mark_duplicates,
    db_reopen_duplicates,
)
from role_builder.services.result_retention import retention_cutoff
from role_builder.twins import Post, contradicts, group_twins

log = structlog.get_logger(__name__)

_WITH_AUDIO = {"audio_ready", "queued_transcription", "transcribing"}


@dataclass
class Decisions:
    # Doublon → vidéo gardée à sa place.
    duplicates: dict[UUID, UUID] = field(default_factory=dict)
    reopened: list[UUID] = field(default_factory=list)
    given_up: list[UUID] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.duplicates or self.reopened or self.given_up)


async def settle_twins(*, pool: asyncpg.Pool) -> None:
    """Marque les doublons et rouvre ceux dont l'original n'a rien donné."""
    not_before = retention_cutoff(datetime.now(UTC))
    videos = await db_list_twin_candidates(not_before=not_before, conn=pool)
    # À part de la boucle : sur des milliers de vidéos, le calcul la retiendrait.
    if not await asyncio.to_thread(_decide, videos):
        return
    async with pool.acquire() as conn, conn.transaction():
        await db_lock_requests(sorted({video["user_id"] for video in videos}), conn=conn)
        # Relu sous verrou : une pause ou une relance a pu passer entre-temps.
        videos = await db_list_twin_candidates(not_before=not_before, conn=conn)
        decisions = await asyncio.to_thread(_decide, videos)
        await db_reopen_duplicates(decisions.reopened, conn=conn)
        await db_give_up(decisions.given_up, conn=conn)
        await db_mark_duplicates(decisions.duplicates, conn=conn)
        for item_id in decisions.duplicates:
            await db_close_finished_pause(item_id, conn=conn)
    log.info(
        "twins.settled",
        duplicates=len(decisions.duplicates),
        reopened=len(decisions.reopened),
        given_up=len(decisions.given_up),
    )


def _decide(videos: list[dict[str, Any]]) -> Decisions:
    decisions = Decisions()
    by_creator: dict[tuple[UUID, str], list[dict[str, Any]]] = defaultdict(list)
    for video in videos:
        by_creator[video["user_id"], video["creator"]].append(video)
    for same_creator in by_creator.values():
        by_id = {video["id"]: video for video in same_creator}
        posts = {video["id"]: _post(video) for video in same_creator}
        # Le téléchargement a donné la vraie date de l'original : ce n'était pas la même.
        for post in list(posts.values()):
            kept = posts.get(post.linked_to)
            if kept is not None and contradicts(post, kept):
                decisions.reopened.append(post.key)
        for key in decisions.reopened:
            posts.pop(key, None)
        for group in group_twins(list(posts.values())):
            _decide_group([by_id[key] for key in group], decisions)
    return decisions


def _post(video: dict[str, Any]) -> Post:
    return Post(
        key=video["id"],
        platform=video["platform"],
        title=video["title"],
        published_at=video["published_at"],
        duration_s=video["duration_s"],
        has_text=video["has_text"],
        linked_to=video["duplicate_of"] if video["status"] == "duplicate" else None,
    )


def _decide_group(group: list[dict[str, Any]], decisions: Decisions) -> None:
    kept = _first(group, lambda v: v["has_text"]) or _first(
        group,
        # Un audio déjà là compte même en pause : la reprise le transcrira, et télécharger la
        # jumelle ferait payer deux fois.
        lambda v: v["status"] in _WITH_AUDIO
        or (v["status"] == "pending_download" and v["in_flight"] and not v["paused"]),
    )
    replaced = {"pending_download", "failed", "duplicate"}
    if kept is None:
        # Rien d'obtenu : celles qui attendent restent toutes en file. La première prise
        # écartera les autres, et les réseaux avancent ainsi en parallèle.
        replaced = {"failed", "duplicate"}
        kept = _first(
            group, lambda v: v["status"] == "pending_download" and not v["paused"]
        ) or _next_to_try(group)
        if kept is not None and kept["status"] == "duplicate":
            decisions.reopened.append(kept["id"])
    if kept is None:
        failed = {v["id"] for v in group if v["status"] == "failed"}
        decisions.given_up += [
            v["id"] for v in group if v["error"] is not None and v["duplicate_of"] in failed
        ]
        return
    for video in group:
        settled = video["status"] == "duplicate" and video["duplicate_of"] == kept["id"]
        # `in_flight` : son échec n'est pas fini d'écrire, il effacerait le marquage.
        if (
            video is not kept
            and video["status"] in replaced
            and not video["in_flight"]
            and not settled
        ):
            decisions.duplicates[video["id"]] = kept["id"]


def _next_to_try(group: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Doublon à rouvrir parce que son original a échoué ou est en pause."""
    stuck = {v["id"] for v in group if v["status"] in ("failed", "pending_download")}
    return _first(
        group,
        lambda v: v["status"] == "duplicate"
        # Déjà essayée sans succès, la reprendre tournerait en rond.
        and v["error"] is None
        and not v["paused"]
        and v["duplicate_of"] in stuck,
    )


def _first(
    group: list[dict[str, Any]], wanted: Callable[[dict[str, Any]], bool]
) -> dict[str, Any] | None:
    return next((video for video in group if wanted(video)), None)
