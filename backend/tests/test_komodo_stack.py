"""deploy/komodo/*.toml : cohérence avec le compose et absence de secret."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")


FILES = ["roles.toml", "roles-uat.toml"]


def _config(file: str) -> dict[str, Any]:
    raw = tomllib.loads((ROOT / "deploy/komodo" / file).read_text(encoding="utf-8"))
    return raw["stack"][0]["config"]


def _environment(file: str) -> dict[str, str]:
    lines = _config(file)["environment"].splitlines()
    pairs = [line.split("=", 1) for line in lines if line.strip() and not line.startswith("#")]
    return {key.strip(): value.strip() for key, value in pairs}


@pytest.mark.parametrize("file", FILES)
def test_every_mandatory_compose_variable_is_provided(file: str) -> None:
    mandatory = set(re.findall(r"\$\{([A-Z0-9_]+):\?", COMPOSE))

    assert mandatory
    assert mandatory <= set(_environment(file))


@pytest.mark.parametrize("file", FILES)
def test_every_provided_variable_is_used_by_the_compose(file: str) -> None:
    """Une clef mal orthographiée serait ignorée en silence par compose."""
    assert set(_environment(file)) <= set(re.findall(r"\$\{([A-Z0-9_]+)", COMPOSE))


@pytest.mark.parametrize("file", FILES)
def test_secrets_are_references_never_values(file: str) -> None:
    secrets = {
        key: value
        for key, value in _environment(file).items()
        if re.search(r"PASSWORD|SECRET|TOKEN|_KEY", key)
    }

    assert len(secrets) == 6
    assert all(re.fullmatch(r"\[\[ROLES_[A-Z_]+:(HEX|BASE64)-\d+\]\]", value) for value in secrets.values())


def test_dev_and_uat_share_neither_variable_nor_port_nor_folder() -> None:
    dev, uat = (_environment(file) for file in FILES)

    for key in dev:
        if "[[" in dev[key] or key.endswith("_PORT") or key in ("IMAGE_TAG", "AUDIO_VOLUME_HOST_DIR"):
            assert dev[key] != uat[key], key
    assert (_config("roles.toml")["branch"], dev["IMAGE_TAG"]) == ("dev", "dev")
    assert (_config("roles-uat.toml")["branch"], uat["IMAGE_TAG"]) == ("main", "uat")
