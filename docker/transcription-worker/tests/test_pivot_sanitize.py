"""Tests de sanitize_for_jsonb — ce que PostgreSQL refuse dans un jsonb."""
from __future__ import annotations

from worker.pivot import sanitize_for_jsonb


def test_nul_characters_are_removed_at_every_depth() -> None:
    value = {"segments": [{"text": "a\u0000b", "words": [{"word": "\u0000"}]}]}
    assert sanitize_for_jsonb(value) == {"segments": [{"text": "ab", "words": [{"word": ""}]}]}


def test_nul_character_in_a_key_is_removed() -> None:
    assert sanitize_for_jsonb({"cl\u0000ef": 1}) == {"clef": 1}


def test_non_finite_numbers_become_null() -> None:
    value = [float("nan"), float("inf"), float("-inf"), 0.5]
    assert sanitize_for_jsonb(value) == [None, None, None, 0.5]


def test_ordinary_values_are_untouched() -> None:
    value = {"texte": "é — \\u0000 littéral", "n": 3, "ok": True, "vide": None}
    assert sanitize_for_jsonb(value) == value


def test_lone_surrogate_is_replaced() -> None:
    """Un emoji coupé en deux par un horodatage au mot : jsonb le refuse aussi."""
    assert sanitize_for_jsonb({"word": "ok\ud83d"}) == {"word": "ok?"}
