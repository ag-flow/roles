#!/usr/bin/env python3
"""Prépare la livraison d'une stack dans Komodo : variables, puis Resource Sync.

    python3 deploy/komodo/setup_komodo.py [deploy/komodo/<stack>.toml]

À lancer par un humain : il saisit sa clé d'API Komodo, qui n'est ni affichée ni
enregistrée. Relançable : ce qui existe déjà dans Komodo n'est jamais modifié.
Rien n'est déployé ici. Python 3.11 minimum, aucune dépendance.
"""

from __future__ import annotations

import base64
import getpass
import json
import re
import secrets
import sys
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_TOML = Path(__file__).resolve().parent / "roles.toml"
MIN_PASSWORD_LENGTH = 12
FERNET_COMMAND = "openssl rand -base64 32 | tr '+/' '-_'"


class SetupError(Exception):
    """Erreur à montrer telle quelle, sans trace d'exécution."""


@dataclass(frozen=True)
class Wanted:
    name: str
    instruction: str

    @property
    def is_asked(self) -> bool:
        return self.instruction.startswith("demander")

    @property
    def is_secret(self) -> bool:
        return not self.is_asked or self.instruction.startswith("demander secret")

    @property
    def label(self) -> str:
        return self.instruction.partition(":")[2].strip()


def parse_environment(environment: str) -> list[Wanted]:
    wanted: list[Wanted] = []
    previous = ""
    for line in map(str.strip, environment.splitlines()):
        match = re.search(r"=\s*\[\[([A-Z_][A-Z0-9_]*)\]\]$", line)
        if match:
            instruction = previous.removeprefix("#").strip()
            if not previous.startswith("#") or not _is_known(instruction):
                raise SetupError(f"{match[1]} : consigne absente ou inconnue au-dessus de la ligne")
            wanted.append(Wanted(match[1], instruction))
        elif "[[" in line and not line.startswith("#"):
            # Komodo laisse tel quel un [[NOM]] qu'il ne résout pas : le service
            # démarrerait avec ce texte pour mot de passe.
            raise SetupError(f"référence illisible : {line.split('=')[0].strip()}")
        previous = line
    return wanted


def _is_known(instruction: str) -> bool:
    return (
        re.fullmatch(r"openssl rand -hex \d+", instruction) is not None
        or instruction == FERNET_COMMAND
        or re.fullmatch(r"demander( secret)? : .+", instruction) is not None
    )


def generate(instruction: str) -> str:
    """Équivalent Python de la commande : rien du fichier n'est passé à un shell."""
    if instruction == FERNET_COMMAND:
        return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    return secrets.token_hex(int(instruction.rsplit(" ", 1)[1]))


def ask(item: Wanted) -> str:
    if item.is_secret:
        value = getpass.getpass(f"{item.label} ({MIN_PASSWORD_LENGTH} caractères minimum) : ")
        if len(value) < MIN_PASSWORD_LENGTH:
            raise SetupError("mot de passe trop court")
        if getpass.getpass("Confirme : ") != value:
            raise SetupError("les deux saisies diffèrent")
    else:
        value = input(f"{item.label} : ").strip().rstrip("/")
    # `$`, `#`, guillemets et espaces changeraient de sens dans le .env de compose.
    if not re.fullmatch(r"[A-Za-z0-9._~:/@%+=,!-]+", value):
        raise SetupError("valeur vide ou caractère interdit (lettres, chiffres et ._~:/@%+=,!-)")
    return value


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # Suivre une redirection enverrait la clé d'API à un autre hôte.
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class Komodo:
    def __init__(self, url: str, key: str, secret: str) -> None:
        if not re.fullmatch(r"https?://[A-Za-z0-9.-]+(:\d+)?", url):
            raise SetupError("adresse Komodo attendue : https://hote ou http://hote:port")
        self._url = url
        self._headers = {
            "x-api-key": key,
            "x-api-secret": secret,
            "content-type": "application/json",
            "user-agent": "setup-komodo",
        }
        self._opener = urllib.request.build_opener(_NoRedirect)

    def call(self, family: str, kind: str, params: dict[str, Any]) -> Any:
        body = json.dumps({"type": kind, "params": params}).encode()
        request = urllib.request.Request(f"{self._url}/{family}", body, self._headers)
        try:
            with self._opener.open(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            # Le corps de la réponse n'est pas affiché : il peut citer la requête,
            # donc la valeur d'un secret.
            hint = {401: "clé d'API refusée", 403: "clé d'un compte non administrateur"}
            detail = hint.get(exc.code, "redirection" if 300 <= exc.code < 400 else "refus")
            raise SetupError(f"{kind} : HTTP {exc.code}, {detail}") from None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise SetupError(f"{kind} : Komodo injoignable ({type(exc).__name__})") from None


def repository_path(path: Path) -> str:
    for parent in path.parents:
        if (parent / ".git").exists():
            return path.relative_to(parent).as_posix()
    raise SetupError(f"{path} n'est pas dans un dépôt Git")


def run(path: Path, komodo: Komodo, asker: Callable[[Wanted], str] = ask) -> None:
    stack = tomllib.loads(path.read_text(encoding="utf-8"))["stack"][0]
    config = stack["config"]
    wanted = parse_environment(config["environment"])

    known = {variable["name"] for variable in komodo.call("read", "ListVariables", {})}
    syncs = {sync["name"] for sync in komodo.call("read", "ListResourceSyncs", {})}
    missing = [item for item in wanted if item.name not in known]
    # Toutes les saisies avant la première écriture : une faute de frappe ne
    # laisse pas Komodo à moitié préparé.
    values = {
        item.name: asker(item) if item.is_asked else generate(item.instruction) for item in missing
    }

    for item in wanted:
        if item.name in values:
            komodo.call(
                "write",
                "CreateVariable",
                {
                    "name": item.name,
                    "value": values[item.name],
                    "description": f"Stack {stack['name']}",
                    "is_secret": item.is_secret,
                },
            )
        print(f"  variable {item.name} : {'créée' if item.name in values else 'déjà là, gardée'}")

    if stack["name"] not in syncs:
        komodo.call(
            "write",
            "CreateResourceSync",
            {
                "name": stack["name"],
                "config": {
                    "repo": config["repo"],
                    "branch": config["branch"],
                    "resource_path": [repository_path(path)],
                    "delete": False,
                    "managed": False,
                },
            },
        )
    print(f"  sync {stack['name']} : {'déjà là, gardé' if stack['name'] in syncs else 'créé'}")


def main() -> int:
    path = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_TOML
    try:
        komodo = Komodo(
            input("Adresse de Komodo (https://...) : ").strip().rstrip("/"),
            getpass.getpass("Clé d'API (key) : ").strip(),
            getpass.getpass("Clé d'API (secret) : ").strip(),
        )
        run(path, komodo)
    except (SetupError, OSError, KeyError, tomllib.TOMLDecodeError) as exc:
        print(f"Arrêt : {exc}", file=sys.stderr)
        return 1
    print("Prêt. Reste à exécuter le sync puis à déployer la stack.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
