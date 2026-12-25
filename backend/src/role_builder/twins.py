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
from enum import IntEnum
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
    has_text: bool = False
    # Vidéo gardée à sa place lors d'un passage précédent.
    linked_to: Hashable | None = None


class _Rank(IntEnum):
    """De la paire la plus sûre à la moins sûre."""

    # Déjà rapprochées : une vidéo ajoutée depuis ne doit pas défaire la paire, il faudrait
    # la repayer.
    LINKED = 0
    SAME_TITLE = 1
    SAME_POST = 2


_Pair = tuple[_Rank, timedelta, bool, str, Post, Post]


def group_twins(posts: list[Post]) -> list[list[Hashable]]:
    """Groupes d'au moins deux vidéos jumelles, une au plus par réseau."""
    groups = {post.key: [post] for post in posts}
    # Puis les plus proches : une série publiée sous la même légende s'apparie ainsi jour par
    # jour. À égalité, une chaîne envoyée deux fois sert par sa copie qui a déjà son texte.
    pairs = [*_linked_pairs(posts), *_dated_pairs(posts), *_undated_pairs(posts)]
    for *_, a, b in sorted(pairs, key=lambda pair: pair[:4]):
        ours, theirs = groups[a.key], groups[b.key]
        if {post.platform for post in ours} & {post.platform for post in theirs}:
            continue
        if any(contradicts(x, y) for x in ours for y in theirs):
            continue
        ours.extend(theirs)
        for post in theirs:
            groups[post.key] = ours
    distinct = {id(group): group for group in groups.values() if len(group) > 1}
    return [[post.key for post in group] for group in distinct.values()]


def contradicts(a: Post, b: Post) -> bool:
    """Ces deux vidéos ne peuvent pas être la même."""
    if a.published_at is not None and b.published_at is not None:
        if abs(a.published_at - b.published_at) > SAME_TITLE_GAP:
            return True
    return _different_durations(a, b)


def _pair(rank: _Rank, gap: timedelta, a: Post, b: Post) -> _Pair:
    return rank, gap, not (a.has_text or b.has_text), f"{a.key}{b.key}", a, b


def _linked_pairs(posts: list[Post]) -> Iterator[_Pair]:
    by_key = {post.key: post for post in posts}
    for post in posts:
        if (kept := by_key.get(post.linked_to)) is not None:
            yield _pair(_Rank.LINKED, timedelta(0), post, kept)


def _dated_pairs(posts: list[Post]) -> Iterator[_Pair]:
    dated = sorted(
        (post for post in posts if post.published_at is not None),
        key=lambda post: (post.published_at, str(post.key)),
    )
    crowd = _crowded(dated)
    for a, b, gap in _neighbours(dated, SAME_TITLE_GAP):
        if a.platform == b.platform or _different_durations(a, b):
            continue
        if _same_title(a.title, b.title):
            yield _pair(_Rank.SAME_TITLE, gap, a, b)
        elif (
            gap <= SAME_POST_GAP
            # Sans le titre, l'instant seul rapprocherait deux vidéos programmées à la même heure.
            and a.duration_s is not None
            and b.duration_s is not None
            and not {a.key, b.key} & crowd
        ):
            yield _pair(_Rank.SAME_POST, gap, a, b)


def _undated_pairs(posts: list[Post]) -> Iterator[_Pair]:
    # Par début de titre : comparer chaque vidéo à toutes les autres figerait le serveur.
    by_start: dict[str, list[Post]] = defaultdict(list)
    for post in posts:
        by_start[_plain(post.title or "")[:_MIN_TITLE]].append(post)
    for a in posts:
        if a.published_at is not None or a.duration_s is None:
            continue
        for b in by_start[_plain(a.title or "")[:_MIN_TITLE]]:
            if (
                a.platform != b.platform
                and b.duration_s is not None
                and not _different_durations(a, b)
                and _same_title(a.title, b.title)
            ):
                yield _pair(_Rank.SAME_TITLE, SAME_TITLE_GAP, a, b)


def _neighbours(
    dated: list[Post], within: timedelta
) -> Iterator[tuple[Post, Post, timedelta]]:
    dates = [post.published_at for post in dated]
    for index, a in enumerate(dated):
        for b in dated[index + 1 : bisect_right(dates, a.published_at + within)]:
            yield a, b, b.published_at - a.published_at


def _crowded(dated: list[Post]) -> set[Hashable]:
    """Vidéos dont l'instant ne suffit pas à désigner la jumelle."""
    # Par date et non par vidéo : une chaîne envoyée deux fois n'en publie pas deux.
    near = {post.key: {(post.platform, post.published_at)} for post in dated}
    for a, b, _ in _neighbours(dated, SAME_POST_GAP):
        near[a.key].add((b.platform, b.published_at))
        near[b.key].add((a.platform, a.published_at))
    return {
        key for key, seen in near.items() if len({platform for platform, _ in seen}) < len(seen)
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
