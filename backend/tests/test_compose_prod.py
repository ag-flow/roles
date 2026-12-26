"""docker-compose.yml : gardes du déploiement de production.

Le fichier est joué par Komodo, sans dev-deploy.sh pour compléter un `.env`
incomplet : ce qui manque doit arrêter le déploiement, pas démarrer ouvert.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "docker-compose.yml"

REQUIRED = [
    "IMAGE_TAG",
    "POSTGRES_PASSWORD",
    "SECRET_ENCRYPTION_KEY",
    "AUDIO_VOLUME_HOST_DIR",
    "NEXTAUTH_SECRET",
    "NEXTAUTH_URL",
    "LOCAL_ADMIN_SECRET",
    "EMAIL_HASH_KEY",
]


def _services() -> dict[str, Any]:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]


def _references() -> list[tuple[str, str]]:
    """Couples (variable, opérateur) de chaque `${VAR…}` hors commentaires."""
    body = re.sub(r"^\s*#.*$", "", COMPOSE.read_text(encoding="utf-8"), flags=re.M)
    return re.findall(r"\$\{([A-Z0-9_]+)(:[?-])?", body)


@pytest.mark.parametrize("name", REQUIRED)
def test_missing_required_variable_stops_the_deployment(name: str) -> None:
    operators = [op for var, op in _references() if var == name]

    assert operators, f"{name} n'est pas transmise"
    assert set(operators) == {":?"}


def test_authentication_cannot_be_disabled_from_the_env() -> None:
    assert _services()["backend"]["environment"]["DISABLE_AUTH"] == "false"


def test_database_is_not_published_on_the_host() -> None:
    assert "ports" not in _services()["postgres"]


def test_backend_only_receives_keys_known_to_settings() -> None:
    from role_builder.config import Settings

    environment = _services()["backend"]["environment"]

    assert {key.lower() for key in environment} <= set(Settings.model_fields)


def test_every_variable_is_documented_in_env_example() -> None:
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    documented = set(re.findall(r"^([A-Z0-9_]+)=", example, flags=re.M))

    assert {var for var, _ in _references()} <= documented


def test_no_file_of_the_repository_is_mounted() -> None:
    """Un chemin relatif n'existe pas si le compose est collé dans Komodo."""
    volumes = [v for s in _services().values() for v in s.get("volumes", [])]

    assert not [v for v in volumes if v.startswith(".")]


def test_downloader_is_kept_away_from_the_rest() -> None:
    """Il traite des contenus d'Internet et n'authentifie pas ses appels : ni port
    publié, ni accès à la base, ni secret d'infrastructure."""
    services = _services()
    downloader = services["downloader"]

    assert "ports" not in downloader
    assert downloader["networks"] == ["downloads"]
    assert [n for n, s in services.items() if "downloads" in s.get("networks", [])] == [
        "backend",
        "downloader",
    ]
    assert set(downloader["environment"]) == {
        "AUDIO_VOLUME_DIR", "YT_DLP_DIR", "WEB_FILE_MAX_MB",
    }  # fmt: skip


def test_downloader_and_backend_share_the_audio_folder() -> None:
    services = _services()

    (audio,) = services["backend"]["volumes"]
    assert audio in services["downloader"]["volumes"]


def test_adopted_yt_dlp_survives_a_redeployment() -> None:
    downloader = _services()["downloader"]

    assert f"yt_dlp:{downloader['environment']['YT_DLP_DIR']}" in downloader["volumes"]
