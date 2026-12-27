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

    assert ACTION.split(marker)[1] == ACTION_UAT.split(marker)[1]


def test_uat_is_deployed_then_published_at_its_own_address() -> None:
    result = _run(args=ARGS_UAT, toml=STACK_UAT, action=ACTION_UAT)

    assert result["error"] is None
    assert [event[0] for event in result["events"]] == ["DeployStack", "probe", "route"]
    assert result["events"][0][1] == {"stack": "roles-uat"}
    assert result["events"][-1][2] == {
        "hostname": "uat.example.org",
        "service": "http://192.0.2.1:3420",
    }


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
