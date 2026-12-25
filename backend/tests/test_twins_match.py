"""Reconnaître la même vidéo publiée sur plusieurs réseaux."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from role_builder.twins import Post, group_twins

NOON = datetime(2026, 12, 1, 12, tzinfo=UTC)
TITLE = "8 réflexes UX que les meilleurs SaaS ont tous"


def _post(
    key: str, title: str = TITLE, *, minutes: float | None = 0, duration_s: int | None = None
) -> Post:
    """`key` commence par le réseau : `i1` pour Instagram, `t1` TikTok, `y1` YouTube."""
    return Post(
        key=key,
        platform=key[0],
        title=title,
        published_at=None if minutes is None else NOON + timedelta(minutes=minutes),
        duration_s=duration_s,
    )


def _groups(*posts: Post) -> list[list[str]]:
    return sorted(sorted(group) for group in group_twins(list(posts)))


@pytest.mark.parametrize(
    "other",
    [
        _post("t1", TITLE + " 🤝 #saas #uxdesign", minutes=2),
        _post("t1", "8 REFLEXES UX : que les meilleurs SaaS ont tous !", minutes=20 * 60),
        # Sans rapport dans la légende, mais seules publiées à cet instant.
        _post("t1", "Réponse à @Mar #saas", minutes=9),
    ],
)
def test_same_video_is_recognised(other: Post) -> None:
    assert _groups(_post("i1"), other) == [["i1", "t1"]]


@pytest.mark.parametrize(
    "other",
    [
        _post("t1", "Réponse à @Mar #saas", minutes=11),
        _post("t1", minutes=25 * 60),
        _post("t1", minutes=1, duration_s=90),
        # Le même réseau : la personne l'a publiée deux fois exprès.
        _post("i2", minutes=1),
        # Un titre trop court ne prouve rien.
        _post("t1", "8 réflexes", minutes=60),
        _post("t1", minutes=None),
    ],
)
def test_different_videos_are_kept_apart(other: Post) -> None:
    assert _groups(_post("i1", duration_s=30), other) == []


def test_videos_published_in_a_burst_need_their_title() -> None:
    posts = [
        _post("i1", "Le contraste en deux minutes", minutes=0),
        _post("i2", "La grille en deux minutes", minutes=4),
        _post("t1", "La grille en deux minutes", minutes=1),
        _post("t2", "Réponse à @Mar", minutes=5),
    ]

    assert _groups(*posts) == [["i2", "t1"]]


def test_series_with_the_same_caption_pairs_the_closest() -> None:
    caption = "Commente KIT et je te l’envoie en message"
    posts = [_post(f"{net}{day}", caption, minutes=day * 600 + shift)
             for net, shift in (("i", 0), ("t", 2)) for day in range(3)]  # fmt: skip

    assert _groups(*posts) == [["i0", "t0"], ["i1", "t1"], ["i2", "t2"]]


def test_three_networks_make_one_group() -> None:
    posts = [_post("i1"), _post("t1", minutes=1), _post("y1", minutes=3), _post("y2", "Autre", minutes=900)]

    assert _groups(*posts) == [["i1", "t1", "y1"]]


def test_unknown_date_needs_title_and_duration() -> None:
    known = _post("i1", duration_s=42)

    assert _groups(known, _post("y1", minutes=None, duration_s=43)) == [["i1", "y1"]]
    assert _groups(known, _post("y1", "Autre chose à dire ici", minutes=None, duration_s=42)) == []
