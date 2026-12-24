"""dev-deploy.sh : retrait des clefs obsolètes d'un `.env` existant.

Settings refuse toute clef inconnue : un `.env` d'avant le retrait de MinIO
empêcherait le backend de démarrer hors compose. La fonction est extraite du
script pour être éprouvée sans root, sans git et sans Docker.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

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


def _drop_obsolete(env_file: Path) -> str:
    match = re.search(
        r"^_env_drop_obsolete\(\) \{.*?^\}", SCRIPT.read_text(encoding="utf-8"), re.M | re.S
    )
    assert match is not None, "_env_drop_obsolete absente de dev-deploy.sh"
    script = f"set -euo pipefail\n{match.group(0)}\n_env_drop_obsolete"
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
