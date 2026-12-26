"""Récupère un fichier de l'internet public, et de nulle part ailleurs.

Programme à part, lancé par `web_file` : `python fetch.py <adresse> <fichier> <Mo max>`.
La raison d'un échec est écrite sur la sortie d'erreur.

Écrit à la main, VOLONTAIREMENT : une bibliothèque HTTP ou yt-dlp résoudrait de nouveau
le nom après notre contrôle, et la réponse du DNS peut changer entre les deux.
"""

from __future__ import annotations

import contextlib
import errno
import http.client
import ipaddress
import shutil
import socket
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import SplitResult, quote, urljoin, urlsplit

_TIMEOUT_S = 30
_MAX_REDIRECTS = 5
_BLOCK_BYTES = 1 << 20
_MEGABYTE = 1_000_000
# Le délai de 30 s vaut pour chaque lecture : un octet de temps en temps le contourne, et
# le site garderait une des rares places de téléchargement.
GRACE_S = 60.0
_MIN_BYTES_PER_S = 50_000
# Le volume sert à tous les téléchargements, et plusieurs fichiers arrivent ensemble.
RESERVE_BYTES = 2_000_000_000
# Python transforme ces caractères (« ß » en « ss ») là où un navigateur les garde : le
# nom désignerait un autre site.
_AMBIGUOUS = "ßς\u200c\u200d"
_REDIRECTS = (301, 302, 303, 307, 308)
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; roles-downloader)",
    "Accept": "*/*",
    # Compressé, le fichier échapperait à la limite de taille.
    "Accept-Encoding": "identity",
}
_GLOBAL_IPV6 = ipaddress.ip_network("2000::/3")
# Une seule réponse pour un nom inconnu et pour une adresse interdite : les distinguer
# dirait à l'appelant quels noms existent sur le réseau interne.
_UNREACHABLE = "ce site est introuvable sur internet"
_INVALID = "adresse invalide"


class FetchError(Exception):
    """Fichier non obtenu ; le message est montré à la personne."""


def is_public(address: str) -> bool:
    """Vrai pour une adresse IP de l'internet public."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv4Address):
        return ip.is_global and not ip.is_multicast
    # Hors de 2000::/3 se cachent des IPv4 écrites en IPv6 (::ffff:…, 64:ff9b::…) ;
    # 6to4 et Teredo en portent aussi. Aucun vrai site n'y habite.
    return ip in _GLOBAL_IPV6 and ip.is_global and ip.sixtofour is None and ip.teredo is None


def _connect(host: str, port: int) -> socket.socket:
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise FetchError(_UNREACHABLE) from exc
    # L'adresse contrôlée est celle qu'on contacte : le nom n'est plus jamais relu.
    public = [entry for entry in found if is_public(str(entry[4][0]))]
    if not public:
        raise FetchError(_UNREACHABLE)
    for family, kind, protocol, _name, address in public:
        connection = socket.socket(family, kind, protocol)
        connection.settimeout(_TIMEOUT_S)
        try:
            connection.connect(address)
        except OSError:
            connection.close()
            continue
        return connection
    raise FetchError("ce site ne répond pas")


def _split(url: str) -> tuple[SplitResult, str, int]:
    """Adresse découpée, hôte et port ; tout autre protocole que http(s) est refusé."""
    try:
        parts = urlsplit(url)
        if any(sign in (parts.hostname or "") for sign in _AMBIGUOUS):
            raise FetchError(_INVALID)
        host = (parts.hostname or "").encode("idna").decode("ascii")
        port = parts.port
    except ValueError as exc:
        raise FetchError(_INVALID) from exc
    if parts.scheme not in ("http", "https") or not host:
        raise FetchError(_INVALID)
    return parts, host, port or (443 if parts.scheme == "https" else 80)


def _request(url: str) -> http.client.HTTPResponse:
    parts, host, port = _split(url)
    connection: http.client.HTTPConnection
    raw = _connect(host, port)
    try:
        if parts.scheme == "https":
            connection = http.client.HTTPSConnection(host, port)
            raw = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        else:
            connection = http.client.HTTPConnection(host, port)
        connection.sock = raw
        # Sans cela, http.client pourrait se reconnecter seul, sans le contrôle.
        connection.auto_open = 0
        # `%` gardé : ce qui est déjà encodé ne l'est pas deux fois.
        target = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~")
        if parts.query:
            target += "?" + quote(parts.query, safe="/%:@!$&'()*+,;=~?[]")
        connection.request("GET", target, headers=_HEADERS)
        return connection.getresponse()
    except BaseException:
        raw.close()
        raise


def _open(url: str) -> http.client.HTTPResponse:
    """Réponse finale, chaque redirection repassant par tous les contrôles."""
    for _ in range(_MAX_REDIRECTS + 1):
        response = _request(url)
        location = response.getheader("Location")
        if response.status not in _REDIRECTS or not location:
            return response
        response.close()
        try:
            url = urljoin(url, _readable(location))
        except ValueError as exc:
            raise FetchError(_INVALID) from exc
    raise FetchError("trop de redirections")


def _readable(location: str) -> str:
    """http.client lit les en-têtes en latin-1 ; des accents bruts y sont en UTF-8."""
    try:
        return location.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return location


def _refuse_status(status: int) -> None:
    if status == 200:
        return
    if status in (404, 410):
        raise FetchError("fichier introuvable à cette adresse")
    if status in (401, 403):
        raise FetchError("le site refuse l'accès à ce fichier")
    raise FetchError(f"le site a répondu par une erreur {status}")


def fetch(url: str, target: Path, max_bytes: int) -> None:
    """Écrit dans `target` le fichier de cette adresse."""
    too_big = FetchError(f"ce fichier est trop gros (plus de {max_bytes // _MEGABYTE} Mo)")
    try:
        with contextlib.closing(_open(url)) as response, target.open("wb") as output:
            _refuse_status(response.status)
            announced = response.length
            if announced is not None and announced > max_bytes:
                raise too_big
            received = 0
            started = time.monotonic()
            # `read1` rend ce qui est arrivé ; `read` attendrait un bloc entier.
            while block := response.read1(_BLOCK_BYTES):
                received += len(block)
                elapsed = time.monotonic() - started
                if elapsed > GRACE_S and received < elapsed * _MIN_BYTES_PER_S:
                    raise FetchError("ce site est trop lent")
                if shutil.disk_usage(target.parent).free < RESERVE_BYTES:
                    raise FetchError("plus assez de place pour recevoir ce fichier")
                # Comptée à l'arrivée : la taille annoncée peut manquer ou mentir.
                if received > max_bytes:
                    raise too_big
                output.write(block)
    except ssl.SSLCertVerificationError as exc:
        raise FetchError("le certificat de ce site n'est pas valide") from exc
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise FetchError("plus assez de place pour recevoir ce fichier") from exc
        raise FetchError("la connexion à ce site a été interrompue") from exc
    except http.client.HTTPException as exc:
        raise FetchError("la connexion à ce site a été interrompue") from exc
    # http.client ne signale pas un fichier coupé en route.
    if announced is not None and received < announced:
        raise FetchError("la connexion à ce site a été interrompue")


def main(args: list[str]) -> int:
    url, target, max_megabytes = args
    try:
        fetch(url, Path(target), int(max_megabytes) * _MEGABYTE)
    except FetchError as exc:
        sys.stderr.write(str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
