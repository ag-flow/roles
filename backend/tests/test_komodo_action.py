"""Actions Komodo deploy-dev.ts et deploy-uat.ts, exécutées par Node face à un faux Komodo."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
ACTION = (ROOT / "deploy/komodo/deploy-dev.ts").read_text(encoding="utf-8")
ACTION_UAT = (ROOT / "deploy/komodo/deploy-uat.ts").read_text(encoding="utf-8")
STACK_UAT = tomllib.loads((ROOT / "deploy/komodo/roles-uat.toml").read_text(encoding="utf-8"))
STACK = tomllib.loads((ROOT / "deploy/komodo/roles.toml").read_text(encoding="utf-8"))
ARGS = {
    "repo": "ag-flow/roles",
    "ref": "dev",
    "path": "deploy/komodo/roles.toml",
    "values": {"ROLES_NEXTAUTH_URL": "https://roles.example.org"},
}
SERVERS = [
    {"name": "serveur-uat", "info": {"address": "https://192.0.2.1:8120"}},
    {"name": "komodo1", "info": {"address": "https://192.0.2.8:8120"}},
]

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node absent")

# Même enveloppe que Komodo : script dans une fonction async, trois globales.
HARNESS = """
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const writes = [], fetched = [], out = [], events = [];
const ARGS = input.args;
const TOML = { parse: () => input.toml };
const reply = (status, body) => ({ ok: status < 400, status, text: async () => "", json: async () => body });
const setTimeout = (resolve) => resolve();
const fetch = async (url, options = {}) => {
  fetched.push(url);
  if (url.startsWith("https://raw.")) return reply(200);
  if (!url.includes("/ingress")) {
    const status = input.answers.length > 1 ? input.answers.shift() : input.answers[0];
    events.push(["probe", url, status]);
    if (!status) throw new TypeError("connexion refusée");
    return reply(status);
  }
  if (options.headers.authorization !== "Bearer cle-cloudflare") return reply(401, { detail: "clé" });
  if (options.method === "POST") {
    events.push(["route", url, JSON.parse(options.body)]);
    return reply(input.route_status, { detail: "refus du tunnel" });
  }
  return input.rule ? reply(200, input.rule) : reply(404, { detail: "No rule" });
};
const console = { log: (line) => out.push(line) };
const komodo = {
  read: async (kind) =>
    ({ ListVariables: input.variables, ListStacks: input.stacks, ListServers: input.servers })[kind],
  execute_and_poll: async (kind, params) => {
    events.push([kind, params]);
    return { success: input.deployed };
  },
  write: async (kind, params) => { writes.push([kind, params]); },
};
async function main() {
%s
}
main().then(() => null, (e) => e.message).then((error) =>
  process.stdout.write(JSON.stringify({ writes, fetched, out, events, error })));
"""


def _run(
    args: dict[str, Any] = ARGS,
    toml: dict[str, Any] = STACK,
    variables: tuple[str, ...] = (),
    stacks: tuple[dict[str, str], ...] = (),
    known_value: str = "https://ancien.example.org",
    action: str = ACTION,
    cloudflare_key: str | None = "cle-cloudflare",
    **world: Any,
) -> dict[str, Any]:
    payload = {
        "args": args,
        "toml": toml,
        "variables": [{"name": name, "value": known_value} for name in variables],
        "stacks": list(stacks),
        "servers": SERVERS,
        "answers": [200],
        "rule": None,
        "route_status": 201,
        "deployed": True,
        **world,
    }
    if cloudflare_key is not None:
        payload["variables"].append({"name": "CLOUDFLARE_MANAGER_KEY", "value": cloudflare_key})
    done = subprocess.run(
        ["node", "-e", HARNESS % action],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)


def _created(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for kind, p in result["writes"] if kind == "CreateVariable"}


def _with_environment(environment: str) -> dict[str, Any]:
    config = {**STACK["stack"][0]["config"], "environment": environment}
    return {"stack": [{"config": config}]}


def test_first_delivery_creates_variables_then_the_stack() -> None:
    result = _run()

    assert result["error"] is None
    created = _created(result)
    assert len(created) == 8
    assert len(created["ROLES_POSTGRES_PASSWORD"]["value"]) == 48
    key = created["ROLES_SECRET_ENCRYPTION_KEY"]["value"]
    assert len(base64.urlsafe_b64decode(key)) == 32
    assert [n for n, v in created.items() if not v["is_secret"]] == ["ROLES_NEXTAUTH_URL"]
    kind, params = result["writes"][-1]
    assert kind == "CreateStack"
    assert params["name"] == "roles-dev"
    assert params["config"]["server"] == "komodo1"
    assert params["config"]["file_contents"] == ""
    environment = params["config"]["environment"]
    assert "POSTGRES_PASSWORD = [[ROLES_POSTGRES_PASSWORD]]\n" in environment
    assert "IMAGE_TAG = dev\n" in environment
    assert not [v for v in created.values() if v["value"] in environment]
    assert result["fetched"][0] == (
        "https://raw.githubusercontent.com/ag-flow/roles/dev/deploy/komodo/roles.toml"
    )


def test_next_delivery_keeps_variables_and_needs_no_value() -> None:
    names = tuple(_created(_run()))

    result = _run(
        args={**ARGS, "values": {}}, variables=names, stacks=({"id": "abc", "name": "roles-dev"},)
    )

    assert result["error"] is None
    assert [kind for kind, _ in result["writes"]] == ["UpdateStack"]
    assert result["writes"][0][1]["id"] == "abc"


def test_log_never_shows_a_secret() -> None:
    result = _run()

    log = "\n".join(result["out"])
    assert "ROLES_POSTGRES_PASSWORD" in log
    assert not [v for v in _created(result).values() if v["is_secret"] and v["value"] in log]


@pytest.mark.parametrize(
    "environment",
    [
        "A = [[ROLES_A]]",
        "A = [[ROLES_A:RAND-32]]",
        "A = [[ROLES_A:HEX-4]]",
        "A = [[OSSIE_A:HEX-32]]",
        "A = [[ROLES_UAT_A:HEX-32]]",
        "A = x[[ROLES_A:HEX-32]]y",
        "A = [[ROLES_A:HEX-32]]\nB = [[ROLES_B:INPUT]]",
    ],
)
def test_faulty_environment_is_refused_before_any_write(environment: str) -> None:
    result = _run(toml=_with_environment(environment))

    assert result["error"]
    assert result["writes"] == []


@pytest.mark.parametrize(
    "override",
    [
        {"repo": "ag-flow/autre"},
        {"repo": "x"},
        {"ref": ""},
        {"path": "../x.toml"},
        {"server": "a b"},
        {"values": {"ROLES_NEXTAUTH_URL": "x$HOME"}},
    ],
)
def test_faulty_argument_is_refused_before_any_write(override: dict[str, Any]) -> None:
    result = _run(args={**ARGS, **override})

    assert result["error"]
    assert result["writes"] == []


def test_action_text_is_not_altered_by_komodo_interpolation() -> None:
    assert "[[" not in ACTION


def test_variable_used_twice_is_created_once() -> None:
    twice = "A = [[ROLES_A:HEX-32]]\nB = [[ROLES_A:HEX-32]]"

    result = _run(toml=_with_environment(twice))

    assert result["error"] is None
    assert [kind for kind, _ in result["writes"]] == [
        "CreateVariable",
        "CreateVariable",
        "CreateStack",
    ]


def test_default_settings_apply_to_every_project() -> None:
    result = _run()

    config = result["writes"][-1][1]["config"]
    for name in ("poll_for_updates", "auto_update", "webhook_enabled", "webhook_force_deploy"):
        assert config[name] is True
    assert config["post_deploy"]["command"] == "docker image prune -f || true"
    secret = _created(result)["ROLES_WEBHOOK_SECRET"]
    assert secret["is_secret"] is True
    assert config["webhook_secret"] == secret["value"]


def test_project_can_override_a_default_setting() -> None:
    config = {**STACK["stack"][0]["config"], "auto_update": False}

    result = _run(toml={"stack": [{"config": config}]})

    assert result["writes"][-1][1]["config"]["auto_update"] is False


def test_existing_webhook_secret_is_reused() -> None:
    result = _run(variables=("ROLES_WEBHOOK_SECRET",))

    assert "ROLES_WEBHOOK_SECRET" not in _created(result)
    assert result["writes"][-1][1]["config"]["webhook_secret"] == "https://ancien.example.org"


def test_empty_webhook_secret_is_refused() -> None:
    result = _run(variables=("ROLES_WEBHOOK_SECRET",), known_value="")

    assert "ROLES_WEBHOOK_SECRET" in result["error"]
    assert result["writes"] == []


def test_stack_of_another_name_is_left_alone() -> None:
    result = _run(stacks=({"id": "abc", "name": "roles"},))

    assert result["writes"][-1][0] == "CreateStack"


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
    assert len(created) == 8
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
