"""Action deploy-dev.ts : déploiement, puis route publique dans Cloudflare Manager."""

from __future__ import annotations

import copy
import shutil
from typing import Any

import pytest

from tests.test_komodo_action import ACTION, ARGS, STACK, _run

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node absent")

TARGET = "http://192.0.2.8:3410"
RULE = {"hostname": "roles.example.org", "service": TARGET}


def _kinds(result: dict[str, Any]) -> list[str]:
    return [event[0] for event in result["events"]]


def test_route_is_added_once_the_deployed_stack_answers() -> None:
    result = _run(answers=[0, 502, 307])

    assert result["error"] is None
    assert _kinds(result) == ["DeployStack", "probe", "probe", "probe", "route"]
    assert result["events"][0][1] == {"stack": "roles-dev"}
    assert result["events"][-1][2] == RULE


def test_route_already_in_place_is_not_written_again() -> None:
    result = _run(rule=RULE)

    assert result["error"] is None
    assert _kinds(result) == ["DeployStack", "probe"]


@pytest.mark.parametrize(
    "rule", [{**RULE, "service": "http://192.0.2.9:80"}, {**RULE, "path": "^/api"}]
)
def test_route_leading_elsewhere_stops_before_deploying(rule: dict[str, str]) -> None:
    result = _run(rule=rule)

    assert "roles.example.org" in result["error"]
    assert result["events"] == []


@pytest.mark.parametrize("key", [None, "", "mauvaise-cle"])
def test_unusable_key_stops_before_deploying(key: str | None) -> None:
    result = _run(cloudflare_key=key)

    assert result["error"]
    assert "mauvaise-cle" not in result["error"] + "".join(result["out"])
    assert result["events"] == []


def test_failed_deployment_adds_no_route() -> None:
    result = _run(deployed=False)

    assert "roles-dev" in result["error"]
    assert _kinds(result) == ["DeployStack"]


def test_silent_service_adds_no_route() -> None:
    result = _run(answers=[0])

    assert TARGET in result["error"]
    assert "route" not in _kinds(result)


def test_refusal_of_the_tunnel_is_reported() -> None:
    result = _run(route_status=500)

    assert "refus du tunnel" in result["error"]


def test_slow_tunnel_restart_is_a_success_when_the_route_is_saved() -> None:
    result = _run(route_timeout="saved")

    assert result["error"] is None
    assert _kinds(result).count("route") == 1
    assert "roles.example.org" in result["out"][-1]


def test_timeout_without_saved_route_is_a_failure() -> None:
    result = _run(route_timeout="lost")

    assert "roles.example.org" in result["error"]


@pytest.mark.parametrize(
    "info",
    [
        {"address": "https://periphery:8120", "external_address": "http://192.0.2.8"},
        {"address": "192.0.2.8:8120"},
    ],
)
def test_server_address_forms(info: dict[str, str]) -> None:
    result = _run(servers=[{"name": "komodo1", "info": info}])

    assert result["events"][-1][2]["service"] == TARGET


@pytest.mark.parametrize("info", [{}, {"address": "https://localhost:8120"}])
def test_server_without_usable_address_stops_before_deploying(info: dict[str, str]) -> None:
    result = _run(servers=[{"name": "komodo1", "info": info}])

    assert "External Address" in result["error"]
    assert result["events"] == []


def test_project_without_public_address_is_only_deployed() -> None:
    toml = copy.deepcopy(STACK)
    del toml["stack"][0]["public"]

    result = _run(toml=toml, cloudflare_key=None)

    assert result["error"] is None
    assert _kinds(result) == ["DeployStack"]


@pytest.mark.parametrize("public", [{"url": "ABSENTE", "port": "FRONTEND_PORT"}, {"url": "NEXTAUTH_URL"}])
def test_faulty_public_section_stops_before_deploying(public: dict[str, str]) -> None:
    toml = copy.deepcopy(STACK)
    toml["stack"][0]["public"] = public

    result = _run(toml=toml)

    assert "public" in result["error"]
    assert result["events"] == []


@pytest.mark.parametrize("url", ["ancien", "http://a.example.org", "https://a.example.org/x"])
def test_unusable_public_url_stops_before_deploying(url: str) -> None:
    result = _run(args={**ARGS, "values": {"ROLES_NEXTAUTH_URL": url}})

    assert "public.url" in result["error"]
    assert result["events"] == []


def test_unreachable_target_is_never_forced() -> None:
    assert "force=true" not in ACTION
