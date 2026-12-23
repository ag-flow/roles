"""deploy/komodo/roles.toml : cohérence avec le compose et absence de secret."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")


def _environment() -> dict[str, str]:
    raw = tomllib.loads((ROOT / "deploy/komodo/roles.toml").read_text(encoding="utf-8"))
    lines = raw["stack"][0]["config"]["environment"].splitlines()
    pairs = [line.split("=", 1) for line in lines if line.strip() and not line.startswith("#")]
    return {key.strip(): value.strip() for key, value in pairs}


def test_every_mandatory_compose_variable_is_provided() -> None:
    mandatory = set(re.findall(r"\$\{([A-Z0-9_]+):\?", COMPOSE))

    assert mandatory
    assert mandatory <= set(_environment())


def test_every_provided_variable_is_used_by_the_compose() -> None:
    """Une clef mal orthographiée serait ignorée en silence par compose."""
    assert set(_environment()) <= set(re.findall(r"\$\{([A-Z0-9_]+)", COMPOSE))


def test_secrets_are_references_never_values() -> None:
    secrets = {
        key: value
        for key, value in _environment().items()
        if re.search(r"PASSWORD|SECRET|TOKEN|_KEY", key)
    }

    assert len(secrets) == 6
    assert all(re.fullmatch(r"\[\[ROLES_[A-Z_]+:(HEX|BASE64)-\d+\]\]", value) for value in secrets.values())
