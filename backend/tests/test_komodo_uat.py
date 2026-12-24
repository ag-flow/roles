"""Action Komodo deploy-uat.ts : sa stack et ses variables, séparées de dev."""

from __future__ import annotations

import shutil
import tomllib

import pytest

from tests.test_komodo_action import ACTION, ROOT, STACK, _created, _run

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node absent")

ACTION_UAT = (ROOT / "deploy/komodo/deploy-uat.ts").read_text(encoding="utf-8")
STACK_UAT = tomllib.loads((ROOT / "deploy/komodo/roles-uat.toml").read_text(encoding="utf-8"))
ARGS_UAT = {
    "repo": "ag-flow/roles",
    "ref": "main",
    "path": "deploy/komodo/roles-uat.toml",
    "server": "serveur-uat",
    "values": {"ROLES_UAT_NEXTAUTH_URL": "https://uat.example.org"},
}


def test_both_actions_share_the_same_code() -> None:
    marker = "// --- partie commune ---"

    common = ACTION.split(marker)[1].split("// --- propre à dev ---")[0]
    assert common.strip() == ACTION_UAT.split(marker)[1].strip()


def test_uat_creates_its_own_stack_and_variables() -> None:
    dev_variables = tuple(_created(_run()))

    result = _run(args=ARGS_UAT, toml=STACK_UAT, variables=dev_variables, action=ACTION_UAT)

    assert result["error"] is None
    created = _created(result)
    assert len(created) == 7
    assert all(name.startswith("ROLES_UAT_") for name in created)
    kind, params = result["writes"][-1]
    assert (kind, params["name"]) == ("CreateStack", "roles-uat")
    assert params["config"]["server"] == "serveur-uat"
    assert params["config"]["branch"] == "main"


def test_uat_requires_a_server() -> None:
    args = {key: value for key, value in ARGS_UAT.items() if key != "server"}

    result = _run(args=args, toml=STACK_UAT, action=ACTION_UAT)

    assert "server" in result["error"]
    assert result["writes"] == []


def test_uat_refuses_a_dev_variable() -> None:
    result = _run(args=ARGS_UAT, toml=STACK, action=ACTION_UAT)

    assert result["error"]
    assert result["writes"] == []
