"""Actions Komodo : arguments qui changent d'une livraison à l'autre."""

from __future__ import annotations

import shutil

import pytest

from tests.test_komodo_action import ARGS, _created, _run

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node absent")


def test_new_value_replaces_the_stored_one() -> None:
    names = tuple(_created(_run()))

    result = _run(variables=names)

    assert result["error"] is None
    assert result["writes"][0] == [
        "UpdateVariableValue",
        {"name": "ROLES_NEXTAUTH_URL", "value": "https://roles.example.org"},
    ]
    assert len(result["writes"]) == 2
    assert result["events"][-1][2]["hostname"] == "roles.example.org"


def test_same_value_is_not_written_again() -> None:
    result = _run(variables=("ROLES_NEXTAUTH_URL",), known_value="https://roles.example.org")

    assert "UpdateVariableValue" not in [kind for kind, _ in result["writes"]]


def test_unknown_server_is_refused_before_any_write() -> None:
    result = _run(args={**ARGS, "server": "KOMODO1"})

    assert "komodo1" in result["error"]
    assert result["writes"] == []
