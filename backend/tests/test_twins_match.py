"""Reconnaître la même vidéo publiée sur plusieurs réseaux."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from time import perf_counter

import pytest

from role_builder.twins import Post, contradicts, group_twins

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
        # Sans rapport dans la légende, mais même durée et seules publiées à cet instant.
        _post("t1", "Réponse à @Mar #saas", minutes=9, duration_s=31),
    ],
)
def test_same_video_is_recognised(other: Post) -> None:
    assert _groups(_post("i1", duration_s=30), other) == [["i1", "t1"]]


@pytest.mark.parametrize(
    "other",
    [
        _post("t1", "Réponse à @Mar #saas", minutes=11, duration_s=30),
        # L'instant seul ne suffit pas : la durée manque.
        _post("t1", "Réponse à @Mar #saas", minutes=1),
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
        _post("i1", "Le contraste en deux minutes", minutes=0, duration_s=30),
        _post("i2", "La grille en deux minutes", minutes=4, duration_s=30),
        _post("t1", "La grille en deux minutes", minutes=1, duration_s=30),
        _post("t2", "Réponse à @Mar", minutes=5, duration_s=30),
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


def test_known_pair_is_kept_when_another_video_gets_closer() -> None:
    linked = replace(_post("t1", minutes=5), linked_to="i1")

    assert _groups(_post("i1"), _post("i2", minutes=4), linked) == [["i1", "t1"]]


def test_channel_sent_twice_pairs_with_the_copy_that_has_its_text() -> None:
    copies = [_post("i1", duration_s=30), replace(_post("i2", duration_s=30), has_text=True)]
    other = _post("t1", "Réponse à @Mar", minutes=1, duration_s=30)

    assert _groups(*copies, other) == [["i2", "t1"]]


def test_exact_date_can_disprove_a_pair() -> None:
    undated, dated = _post("y1", minutes=None, duration_s=42), _post("t1", duration_s=42)

    assert not contradicts(undated, dated)
    assert contradicts(replace(undated, published_at=NOON + timedelta(days=7)), dated)
    assert contradicts(_post("y1", duration_s=90), dated)


def test_undated_channel_is_matched_quickly() -> None:
    """Sur la boucle du serveur : comparer chaque paire la figerait."""
    posts = [
        _post(f"{net}{n}", f"{n:05} une astuce de plus", minutes=date and n * 60, duration_s=30)
        for n in range(3000)
        for net, date in (("y", None), ("t", 1))
    ]
    start = perf_counter()

    assert len(group_twins(posts)) == 3000
    assert perf_counter() - start < 1
