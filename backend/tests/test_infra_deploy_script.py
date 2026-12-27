"""infra/03-deploy-rolebuilder.sh : les secrets générés vont dans le `.env`, pas à l'écran."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "infra" / "03-deploy-rolebuilder.sh"


def test_generated_secrets_are_written_but_never_displayed(tmp_path: Path) -> None:
    step = re.search(
        r'^if \[ -f "\$\{INSTALL_DIR\}/\.env" \]; then.*?^fi$',
        SCRIPT.read_text(encoding="utf-8"),
        re.M | re.S,
    )
    assert step is not None, "génération du .env absente du script"
    (tmp_path / ".env.example").write_text(
        "POSTGRES_PASSWORD=\nOPENBAO_DEV_TOKEN=\nDATABASE_URL=\n", encoding="utf-8"
    )

    done = subprocess.run(
        ["bash", "-c", f"set -euo pipefail\n{step.group(0)}"],
        env={
            "INSTALL_DIR": str(tmp_path),
            "GHCR_OWNER": "x",
            "IMAGE_TAG": "x",
            "PATH": "/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=True,
    )

    written = dict(
        line.split("=", 1) for line in (tmp_path / ".env").read_text("utf-8").splitlines()
    )
    for name in ("POSTGRES_PASSWORD", "OPENBAO_DEV_TOKEN"):
        assert len(written[name]) == 32
        assert written[name] not in done.stdout + done.stderr
