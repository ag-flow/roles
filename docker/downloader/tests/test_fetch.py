"""Récupération d'un fichier : seul l'internet public est joignable, quoi que dise l'adresse."""

from __future__ import annotations

import contextlib
import ipaddress
import socket
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from downloader import fetch

MAX = 1_000_000


class _Site(BaseHTTPRequestHandler):
    """Petit site : chaque chemin est un comportement."""

    seen: list[str] = []

    def do_GET(self) -> None:
        self.seen.append(self.path)
        if self.path.startswith("/vers?"):
            self.send_response(302)
            self.send_header("Location", self.path.removeprefix("/vers?"))
            self.end_headers()
            return
        if self.path == "/boucle":
            self.send_response(301)
            self.send_header("Location", "/boucle")
            self.end_headers()
            return
        if self.path.startswith("/code/"):
            self.send_error(int(self.path.removeprefix("/code/")[:3]))
            return
        if self.path == "/accent":
            # Octets UTF-8 bruts, comme les envoient certains sites.
            self.wfile.write("HTTP/1.0 302 Found\r\nLocation: /été.mp4\r\n\r\n".encode())
            return
        self.send_response(200)
        if self.path == "/coupe.mp4":
            self.send_header("Content-Length", "500")
        elif self.path == "/annonce.mp4":
            self.send_header("Content-Length", str(MAX * 10))
        self.end_headers()
        if self.path == "/goutte.mp4":
            with contextlib.suppress(OSError):
                for _ in range(100):
                    self.wfile.write(b"x")
                    time.sleep(0.02)
            return
        self.wfile.write(b"x" * (MAX + 1) if self.path == "/muet.mp4" else b"video")

    def log_message(self, *_args: object) -> None:
        return


@pytest.fixture
def site() -> Iterator[str]:
    _Site.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Le site de test est local : lui seul passe pour public."""
    monkeypatch.setattr(fetch, "is_public", lambda address: address == "127.0.0.1")


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "127.8.8.8", "0.0.0.0", "10.1.2.3", "172.18.0.2", "192.168.10.224",  # noqa: S104
        "169.254.169.254", "100.64.0.1", "224.0.0.1", "255.255.255.255", "192.0.2.1",
        "::1", "::", "fe80::1", "fe80::1%eth0", "fc00::1", "ff02::1", "2001:db8::1",
        # Une adresse IPv4 écrite en IPv6, sous toutes ses formes.
        "::ffff:127.0.0.1", "::ffff:8.8.8.8", "::127.0.0.1", "64:ff9b::7f00:1",
        "2002:7f00:1::", "2001:0:7f00:1::",
    ],
)  # fmt: skip
def test_address_outside_the_public_internet_is_refused(address: str) -> None:
    assert not fetch.is_public(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "93.184.215.14", "2606:4700:4700::1111"])
def test_public_address_is_accepted(address: str) -> None:
    assert fetch.is_public(address)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "127.1", "2130706433", "0x7f.1"])
def test_local_target_receives_no_request(site: str, tmp_path: Path, host: str) -> None:
    with pytest.raises(fetch.FetchError, match="introuvable sur internet"):
        fetch.fetch(f"{site.replace('127.0.0.1', host)}/v.mp4", tmp_path / "v", MAX)

    assert _Site.seen == []


def test_ipv6_loopback_is_refused(tmp_path: Path) -> None:
    with pytest.raises(fetch.FetchError, match="introuvable sur internet"):
        fetch.fetch("http://[::1]:8000/v.mp4", tmp_path / "v", MAX)


def _resolve(monkeypatch: pytest.MonkeyPatch, names: dict[str, list[str]]) -> list[str]:
    asked: list[str] = []

    def getaddrinfo(host: str, port: int, *_a: object, **_k: object) -> list[tuple]:
        asked.append(host)
        if host not in names:
            raise socket.gaierror("inconnu")
        # Une réponse par appel, la dernière répétée : un DNS qui change d'avis.
        address = names[host].pop(0) if len(names[host]) > 1 else names[host][0]
        family = socket.AF_INET6 if ipaddress.ip_address(address).version == 6 else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (address, port))]

    monkeypatch.setattr(fetch.socket, "getaddrinfo", getaddrinfo)
    return asked


def test_public_name_of_a_private_address_is_refused(
    monkeypatch: pytest.MonkeyPatch, site: str, tmp_path: Path
) -> None:
    _resolve(monkeypatch, {"piege.example": ["127.0.0.1"]})
    port = site.rsplit(":", 1)[1]

    with pytest.raises(fetch.FetchError) as forbidden:
        fetch.fetch(f"http://piege.example:{port}/v.mp4", tmp_path / "v", MAX)
    with pytest.raises(fetch.FetchError) as unknown:
        fetch.fetch("http://absent.example/v.mp4", tmp_path / "v", MAX)

    assert _Site.seen == []
    # Même réponse : elle dirait sinon quels noms existent sur le réseau interne.
    assert str(forbidden.value) == str(unknown.value)


def test_contacted_address_is_the_checked_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Le nom répond une adresse publique au contrôle, puis privée : il n'est lu qu'une fois."""
    asked = _resolve(monkeypatch, {"piege.example": ["93.184.215.14", "127.0.0.1"]})
    contacted: list[tuple[str, int]] = []

    def connect(self: socket.socket, address: tuple[str, int]) -> None:
        contacted.append(address[:2])
        raise ConnectionRefusedError

    monkeypatch.setattr(fetch.socket.socket, "connect", connect)

    with pytest.raises(fetch.FetchError, match="ne répond pas"):
        fetch.fetch("http://piege.example/v.mp4", tmp_path / "v", MAX)

    assert asked == ["piege.example"]
    assert contacted == [("93.184.215.14", 80)]


@pytest.mark.parametrize(
    "target", ["http://10.0.0.1/v.mp4", "http://169.254.169.254/latest", "http://[::1]/v.mp4"]
)
@pytest.mark.usefixtures("trusted")
def test_redirect_to_a_private_address_is_refused(site: str, tmp_path: Path, target: str) -> None:
    with pytest.raises(fetch.FetchError, match="introuvable sur internet"):
        fetch.fetch(f"{site}/vers?{target}", tmp_path / "v", MAX)


@pytest.mark.parametrize("target", ["file:///etc/passwd", "ftp://127.0.0.1/v.mp4", "gopher://x/"])
@pytest.mark.usefixtures("trusted")
def test_redirect_to_another_protocol_is_refused(site: str, tmp_path: Path, target: str) -> None:
    with pytest.raises(fetch.FetchError, match="adresse invalide"):
        fetch.fetch(f"{site}/vers?{target}", tmp_path / "v", MAX)


@pytest.mark.usefixtures("trusted")
def test_endless_redirect_stops(site: str, tmp_path: Path) -> None:
    with pytest.raises(fetch.FetchError, match="trop de redirections"):
        fetch.fetch(f"{site}/boucle", tmp_path / "v", MAX)

    assert len(_Site.seen) == 6


@pytest.mark.usefixtures("trusted")
def test_file_is_received_through_a_redirect(site: str, tmp_path: Path) -> None:
    fetch.fetch(f"{site}/vers?/dossier/v.mp4", tmp_path / "v", MAX)

    assert (tmp_path / "v").read_bytes() == b"video"


@pytest.mark.usefixtures("trusted")
def test_accents_spaces_and_token_reach_the_site(site: str, tmp_path: Path) -> None:
    fetch.fetch(f"{site}/été 1/v%20a.mp4?token=a%2Fb#t=3", tmp_path / "v", MAX)

    assert _Site.seen == ["/%C3%A9t%C3%A9%201/v%20a.mp4?token=a%2Fb"]


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("/code/404", "fichier introuvable"),
        ("/code/410", "fichier introuvable"),
        ("/code/401", "refuse l'accès"),
        ("/code/403", "refuse l'accès"),
        ("/code/500", "erreur 500"),
        ("/coupe.mp4", "interrompue"),
        # Annoncé trop gros, puis trop gros sans l'annoncer.
        ("/annonce.mp4", "trop gros"),
        ("/muet.mp4", "trop gros"),
    ],
)
@pytest.mark.usefixtures("trusted")
def test_failure_says_why(site: str, tmp_path: Path, path: str, reason: str) -> None:
    with pytest.raises(fetch.FetchError, match=reason):
        fetch.fetch(f"{site}{path}", tmp_path / "v", MAX)


@pytest.mark.parametrize(
    "url",
    ["http://exemple.fr:99999/v.mp4", "http:///v.mp4", f"http://{'a' * 70}.fr/v.mp4", "http://[x/"],
)
def test_malformed_address_is_refused(tmp_path: Path, url: str) -> None:
    with pytest.raises(fetch.FetchError, match="adresse invalide"):
        fetch.fetch(url, tmp_path / "v", MAX)


@pytest.mark.usefixtures("trusted")
def test_redirect_with_raw_accents_is_followed(site: str, tmp_path: Path) -> None:
    fetch.fetch(f"{site}/accent", tmp_path / "v", MAX)

    assert _Site.seen[-1] == "/%C3%A9t%C3%A9.mp4"


@pytest.mark.parametrize("host", ["straße.de", "βόλος.gr", "a\u200db.fr"])
def test_ambiguous_domain_is_refused(tmp_path: Path, host: str) -> None:
    """Python lirait `strasse.de`, un autre site que celui ouvert par un navigateur."""
    with pytest.raises(fetch.FetchError, match="adresse invalide"):
        fetch.fetch(f"https://{host}/v.mp4", tmp_path / "v", MAX)


@pytest.mark.usefixtures("trusted")
def test_site_sending_drop_by_drop_is_dropped(
    monkeypatch: pytest.MonkeyPatch, site: str, tmp_path: Path
) -> None:
    monkeypatch.setattr(fetch, "GRACE_S", 0.1)

    with pytest.raises(fetch.FetchError, match="trop lent"):
        fetch.fetch(f"{site}/goutte.mp4", tmp_path / "v", MAX)


@pytest.mark.usefixtures("trusted")
def test_reception_stops_before_filling_the_disk(
    monkeypatch: pytest.MonkeyPatch, site: str, tmp_path: Path
) -> None:
    monkeypatch.setattr(fetch, "RESERVE_BYTES", 1 << 60)

    with pytest.raises(fetch.FetchError, match="plus assez de place"):
        fetch.fetch(f"{site}/v.mp4", tmp_path / "v", MAX)
