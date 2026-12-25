"""Reconnaît la même vidéo publiée sur plusieurs réseaux par un même producteur.

Dans le doute, deux vidéos restent distinctes : un faux doublon ferait perdre un texte,
un doublon manqué ne coûte qu'une transcription.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Hashable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache

SAME_TITLE_GAP = timedelta(hours=24)
# Un même envoi : des paires au texte identique étaient publiées à deux minutes l'une de l'autre.
SAME_POST_GAP = timedelta(minutes=10)
SAME_DURATION_S = 3
# Les réseaux coupent ou complètent les titres : seul le début se compare. Trop court, il ne
# distingue rien.
_TITLE_START = 30
_MIN_TITLE = 15


@dataclass(frozen=True)
class Post:
    key: Hashable
    platform: str
    title: str | None
    # None aussi quand la date n'est qu'approchée.
    published_at: datetime | None
    duration_s: int | None


def group_twins(posts: list[Post]) -> list[list[Hashable]]:
    """Groupes d'au moins deux vidéos jumelles, une au plus par réseau."""
    groups = {post.key: [post] for post in posts}
    # Les titres identiques d'abord, puis les plus proches : une série publiée sous la même
    # légende s'apparie ainsi jour par jour.
    for *_, a, b in sorted(_pairs(posts), key=lambda pair: pair[:3]):
        ours, theirs = groups[a.key], groups[b.key]
        if {post.platform for post in ours} & {post.platform for post in theirs}:
            continue
        if any(_different_durations(x, y) for x in ours for y in theirs):
            continue
        ours.extend(theirs)
        for post in theirs:
            groups[post.key] = ours
    distinct = {id(group): group for group in groups.values() if len(group) > 1}
    return [[post.key for post in group] for group in distinct.values()]


def _pairs(posts: list[Post]) -> Iterator[tuple[bool, timedelta, str, Post, Post]]:
    """Paires possibles, de la plus sûre à la moins sûre : titre différent, puis écart."""
    dated = sorted(
        (post for post in posts if post.published_at is not None),
        key=lambda post: (post.published_at, str(post.key)),
    )
    dates = [post.published_at for post in dated]
    crowd = _crowded(dated)
    for index, a in enumerate(dated):
        for b in dated[index + 1 : bisect_right(dates, a.published_at + SAME_TITLE_GAP)]:
            if a.platform == b.platform or _different_durations(a, b):
                continue
            gap = b.published_at - a.published_at
            same_title = _same_title(a.title, b.title)
            if same_title or (gap <= SAME_POST_GAP and not {a.key, b.key} & crowd):
                yield not same_title, gap, f"{a.key}{b.key}", a, b
    for a in (post for post in posts if post.published_at is None and post.duration_s is not None):
        for b in posts:
            if (
                a.platform != b.platform
                and b.duration_s is not None
                and not _different_durations(a, b)
                and _same_title(a.title, b.title)
            ):
                yield False, SAME_TITLE_GAP, f"{a.key}{b.key}", a, b


def _crowded(dated: list[Post]) -> set[Hashable]:
    """Vidéos dont l'instant ne suffit pas à désigner la jumelle."""
    near: dict[Hashable, list[str]] = defaultdict(list)
    dates = [post.published_at for post in dated]
    for index, a in enumerate(dated):
        for b in dated[index + 1 : bisect_right(dates, a.published_at + SAME_POST_GAP)]:
            near[a.key].append(b.platform)
            near[b.key].append(a.platform)
    platform = {post.key: post.platform for post in dated}
    return {
        key
        for key, platforms in near.items()
        if len({platform[key], *platforms}) <= len(platforms)
    }


def _different_durations(a: Post, b: Post) -> bool:
    if a.duration_s is None or b.duration_s is None:
        return False
    return abs(a.duration_s - b.duration_s) > SAME_DURATION_S


def _same_title(a: str | None, b: str | None) -> bool:
    ours, theirs = _plain(a or ""), _plain(b or "")
    size = min(len(ours), len(theirs), _TITLE_START)
    return size >= _MIN_TITLE and ours[:size] == theirs[:size]


@lru_cache(maxsize=20_000)
def _plain(title: str) -> str:
    """Les mots seuls, sans hashtags, accents, emojis ni ponctuation."""
    without_tags = re.sub(r"#\w+", " ", title.lower())
    letters = unicodedata.normalize("NFKD", without_tags)
    kept = "".join(char for char in letters if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", kept))
