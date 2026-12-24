"""Codes et jetons OAuth : fabrication et durée de vie."""

from __future__ import annotations

import secrets
from datetime import timedelta

# Différents de celui d'une clé d'API (`roles_`) : un jeton OAuth n'ouvre que le MCP, et
# doit se reconnaître sans lecture en base.
ACCESS_PREFIX = "mcpat_"
_REFRESH_PREFIX = "mcprt_"
_CODE_PREFIX = "mcpac_"

CODE_LIFETIME = timedelta(minutes=5)
ACCESS_LIFETIME = timedelta(hours=1)
# Repart de zéro à chaque usage : seul un accès abandonné s'éteint.
REFRESH_LIFETIME = timedelta(days=60)


def is_access_token(token: str) -> bool:
    return token.startswith(ACCESS_PREFIX)


def new_access_token() -> str:
    return ACCESS_PREFIX + secrets.token_urlsafe(32)


def new_refresh_token() -> str:
    return _REFRESH_PREFIX + secrets.token_urlsafe(32)


def new_code() -> str:
    return _CODE_PREFIX + secrets.token_urlsafe(32)
