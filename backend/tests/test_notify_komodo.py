"""notify_komodo.py : appel signé du webhook Komodo après publication."""

from __future__ import annotations

import hashlib
import hmac
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / ".github/scripts/notify_komodo.py"
SECRETS = {"KOMODO_DEV_WEBHOOK_SECRET": "s-dev", "KOMODO_UAT_WEBHOOK_SECRET": "s-uat"}


@pytest.fixture
def komodo() -> Iterator[dict[str, Any]]:
    """Vérifie la signature comme Komodo : HMAC-SHA256 du corps brut."""
    state: dict[str, Any] = {"paths": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 — nom imposé par http.server
            body = self.rfile.read(int(self.headers["content-length"]))
            secret, ref = (b"s-uat", b"main") if "-uat/" in self.path else (b"s-dev", b"dev")
            expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
            good = self.headers["x-hub-signature-256"] == expected and b"refs/heads/" + ref in body
            state["paths"].append(self.path)
            self.send_response(200 if good else 401)
            self.end_headers()

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


def _run(url: str, branch: str, **secrets: str) -> subprocess.CompletedProcess[str]:
    env = {
        "GITHUB_REF": f"refs/heads/{branch}",
        "GITHUB_REPOSITORY": "ag-flow/roles",
        "KOMODO_URL": url,
        **secrets,
    }
    return subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True)


@pytest.mark.parametrize(("branch", "stack"), [("dev", "roles-dev"), ("main", "roles-uat")])
def test_branch_redeploys_its_own_stack(komodo: dict[str, Any], branch: str, stack: str) -> None:
    done = _run(komodo["url"], branch, **SECRETS)

    assert done.returncode == 0, done.stdout + done.stderr
    assert komodo["paths"] == [f"/listener/github/stack/{stack}/deploy"]


def test_missing_secret_warns_without_calling(komodo: dict[str, Any]) -> None:
    done = _run(komodo["url"], "main", KOMODO_DEV_WEBHOOK_SECRET="s-dev")

    assert done.returncode == 0
    assert "::warning::" in done.stdout
    assert komodo["paths"] == []


def test_wrong_secret_fails_without_showing_it(komodo: dict[str, Any]) -> None:
    done = _run(komodo["url"], "dev", KOMODO_DEV_WEBHOOK_SECRET="mauvais-secret")

    assert done.returncode == 1
    assert "401" in done.stdout
    assert "mauvais-secret" not in done.stdout + done.stderr
