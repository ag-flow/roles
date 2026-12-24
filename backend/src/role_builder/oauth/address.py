"""Adresse publique de l'instance, dont dépendent toutes les adresses OAuth."""

from __future__ import annotations

from urllib.parse import urlsplit

from role_builder.config import settings

_LOCAL_HOSTS = {"localhost", "127.0.0.1"}


def public_origin() -> str | None:
    """None : OAuth est fermé, l'accès par clé d'API continue.

    Jamais déduite de la demande reçue : un en-tête `Host` forgé ferait annoncer à
    Claude un autre serveur que celui-ci.
    """
    url = urlsplit(settings.public_url.strip().rstrip("/"))
    is_safe = url.scheme == "https" or (url.scheme == "http" and url.hostname in _LOCAL_HOSTS)
    if not is_safe or not url.hostname or url.username or url.path or url.query or url.fragment:
        return None
    # Forme qu'emploient les clients : l'adresse reçue est comparée à l'identique.
    default_port = ":443" if url.scheme == "https" else ":80"
    return f"{url.scheme}://{url.netloc.lower().removesuffix(default_port)}"


def mcp_address(origin: str) -> str:
    """Adresse à saisir dans Claude, et ressource à laquelle un jeton est lié."""
    return f"{origin}/mcp"


def challenge() -> str:
    """En-tête `WWW-Authenticate` d'un refus : il indique à Claude où se connecter."""
    origin = public_origin()
    if origin is None:
        return "Bearer"
    return f'Bearer resource_metadata="{origin}/.well-known/oauth-protected-resource/mcp"'
