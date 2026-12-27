"""dev-deploy.sh : mise à niveau d'un `.env` existant.

Settings refuse toute clef inconnue : un `.env` d'avant le retrait de MinIO
empêcherait le backend de démarrer hors compose. Les fonctions sont extraites du
script pour être éprouvées sans root, sans git et sans Docker.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "dev-deploy.sh"

OLD_ENV = """\
# MinIO
POSTGRES_PASSWORD=garde-moi
MINIO_ROOT_USER=minioadmin_ab12
MINIO_ROOT_PASSWORD=valeur-secrete
DEPOSIT_MODE=stub
STUB_DEPOSIT_DIR=/tmp/x
DISABLE_DEPOSIT_WORKER=false
LOCAL_ADMIN_ENABLED=true
SCRAPER_IMAGE_TAG=latest
LOCAL_ADMIN_PASSWORD=ancien-mdp
LOCAL_ADMIN_SECRET=garde-aussi
MY_MINIO_NOTE=pas-a-nous
MCP_AUTH_TOKEN=valeur-secrete
"""


def _function(name: str) -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    match = re.search(rf"^{name}\(\) \{{.*?(?:^| )\}}$", text, re.M | re.S)
    assert match is not None, f"{name} absente de dev-deploy.sh"
    return match.group(0)


def _drop_obsolete(env_file: Path) -> str:
    return _run(env_file, "_env_drop_obsolete")


def _run(env_file: Path, name: str, *helpers: str) -> str:
    functions = "\n".join(_function(f) for f in (*helpers, name))
    script = f"set -euo pipefail\n{functions}\n{name}"
    done = subprocess.run(
        ["bash", "-c", script],
        env={"ENV_FILE": str(env_file), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout + done.stderr


def test_obsolete_keys_are_removed_and_the_rest_is_kept(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(OLD_ENV, encoding="utf-8")

    _drop_obsolete(env_file)

    assert env_file.read_text(encoding="utf-8") == (
        "# MinIO\nPOSTGRES_PASSWORD=garde-moi\nLOCAL_ADMIN_SECRET=garde-aussi\nMY_MINIO_NOTE=pas-a-nous\n"
    )


def test_removal_logs_names_but_never_values(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(OLD_ENV, encoding="utf-8")

    output = _drop_obsolete(env_file)

    assert "MINIO_ROOT_PASSWORD" in output
    assert "valeur-secrete" not in output
    assert "ancien-mdp" not in output


def test_second_run_changes_nothing_and_stays_silent(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(OLD_ENV, encoding="utf-8")
    _drop_obsolete(env_file)
    cleaned = env_file.read_text(encoding="utf-8")

    assert _drop_obsolete(env_file) == ""
    assert env_file.read_text(encoding="utf-8") == cleaned


@pytest.mark.parametrize(
    ("before", "expected"),
    [
        # Aucun choix écrit : l'ancien défaut fermait la connexion locale, le nouveau l'ouvre.
        ("KEYCLOAK_ISSUER_URL=https://sso/realms/x\n", "false"),
        ("KEYCLOAK_ISSUER_URL=https://sso/realms/x\nAUTH_LOCAL_ENABLED=\n", "false"),
        # Sans Keycloak, la fermer ne laisserait aucune façon de se connecter.
        ("POSTGRES_PORT=5432\n", "true"),
        ("KEYCLOAK_ISSUER_URL=\n", "true"),
        ("LOCAL_ADMIN_ENABLED=true\n", "true"),
        ("LOCAL_ADMIN_ENABLED=false\n", "false"),
        ("AUTH_LOCAL_ENABLED=true\nLOCAL_ADMIN_ENABLED=false\n", "true"),
        ("AUTH_LOCAL_ENABLED=false\n", "false"),
    ],
)
def test_update_never_opens_local_sign_up_by_itself(
    tmp_path: Path, before: str, expected: str
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(before, encoding="utf-8")

    output = _run(env_file, "_env_keep_local_auth_choice", "_env_get", "_env_set")

    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert [x for x in lines if x.startswith("AUTH_LOCAL_ENABLED=")] == [
        f"AUTH_LOCAL_ENABLED={expected}"
    ]
    # Fermée d'office, elle doit dire comment se rouvrir.
    closed_by_us = expected == "false" and "=false" not in before
    assert ("AUTH_LOCAL_ENABLED=true" in output) is closed_by_us


def test_new_env_file_lets_the_first_account_be_created() -> None:
    example = (SCRIPT.parent / ".env.example").read_text(encoding="utf-8")

    assert "AUTH_LOCAL_ENABLED=true" in example.splitlines()


def test_worker_launcher_settings_are_dropped_but_a_filled_key_is_kept(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "WORKER_IMAGE_TAG=latest\nWORKER_AUTO_STOP_PERIOD_S=60\nDISABLE_WORKER_MANAGER=false\n"
        "DEEPGRAM_API_KEY=\nOPENAI_API_KEY=sk-seule-copie\nIMAGE_TAG=dev\n",
        encoding="utf-8",
    )

    output = _drop_obsolete(env_file)

    # Une clé renseignée peut être la seule copie : mise en commentaire, jamais effacée.
    assert env_file.read_text("utf-8") == "# OPENAI_API_KEY=sk-seule-copie\nIMAGE_TAG=dev\n"
    assert "NOTE : OPENAI_API_KEY" in output
    assert "sk-seule-copie" not in output
    assert _drop_obsolete(env_file) == ""
