"""Demande à Komodo de redéployer la stack de la branche qui vient d'être publiée."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import urllib.error
import urllib.request

ENVIRONMENTS = {"refs/heads/dev": "dev", "refs/heads/main": "uat"}


def main() -> int:
    ref = os.environ["GITHUB_REF"]
    environment = ENVIRONMENTS[ref]
    project = os.environ["GITHUB_REPOSITORY"].split("/")[1].lower()
    stack = f"{project}-{environment}"
    url = os.environ.get("KOMODO_URL", "").rstrip("/")
    secret_name = f"KOMODO_{environment.upper()}_WEBHOOK_SECRET"
    secret = os.environ.get(secret_name, "")
    if not url or not secret:
        # Avertir sans échouer : les images sont bonnes, et un environnement pas
        # encore installé dans Komodo ne doit pas rougir la CI.
        print(f"::warning::{stack} non redéployée : secret KOMODO_URL ou {secret_name} absent")
        return 0

    # Komodo ne lit que `ref`, et le compare à la branche de la stack.
    body = json.dumps({"ref": ref}).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    request = urllib.request.Request(
        f"{url}/listener/github/stack/{stack}/deploy",
        body,
        {
            "content-type": "application/json",
            "x-hub-signature-256": f"sha256={signature}",
            "user-agent": "github-actions",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30):
            pass
    except urllib.error.HTTPError as exc:
        hints = {400: "stack inconnue dans Komodo", 401: f"{secret_name} ne correspond pas"}
        print(f"::error::{stack} : HTTP {exc.code}, {hints.get(exc.code, 'refus')}")
        return 1
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"::error::{stack} : Komodo injoignable ({type(exc).__name__})")
        return 1
    print(f"{stack} : redéploiement demandé")
    return 0


if __name__ == "__main__":
    sys.exit(main())
