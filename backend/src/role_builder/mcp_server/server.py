"""Serveur MCP de `roles` : envoyer un travail, lire un résultat.

Monté comme sous-application ASGI de l'app FastAPI (cf. main.py), pas de
processus séparé. Les outils portent leur nom `roles__*` complet : il reste
le même derrière une passerelle, quelle que soit sa politique de nommage.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from role_builder.mcp_server import tools

_INSTRUCTIONS = (
    "Transcrit des vidéos YouTube, Instagram et TikTok. Envoyer un lien avec "
    "roles__submit_job, puis lire roles__get_result avec l'id rendu : d'abord celui du "
    "travail, pour connaître ses vidéos, puis celui de chaque vidéo, pour son texte. "
    "Une transcription prend plusieurs minutes, une chaîne entière plusieurs jours."
)


def build_mcp() -> FastMCP:
    """Un serveur neuf : son gestionnaire de sessions ne démarre qu'une fois."""
    server = FastMCP(
        "roles",
        instructions=_INSTRUCTIONS,
        # Monté sur /mcp : sans cela l'adresse réelle serait /mcp/mcp (BUG-03).
        streamable_http_path="/",
        # Sans session : chaque demande porte sa clé, et un redéploiement ne
        # coupe pas les clients connectés.
        stateless_http=True,
        json_response=True,
        # Refuserait tout hôte autre que localhost (BUG-04). Cette garde protège un
        # serveur local sans authentification ; ici chaque demande exige une clé.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    server.add_tool(tools.submit_job, name="roles__submit_job")
    server.add_tool(tools.get_result, name="roles__get_result")
    return server


mcp = build_mcp()
