"""Contrat OpenAPI de l'API et du MCP, tel que publié dans `docs/contracts/`."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from role_builder.auth.dependencies import CurrentUser, get_current_user
from role_builder.oauth.address import public_origin

router = APIRouter()

_FILE = Path("docs/contracts/roles-mcp.openapi.json")
# Site d'exemple écrit dans le fichier, remplacé par celui qui le sert.
_EXAMPLE_SITE = "https://roles-dev.yoops.org"


@lru_cache(maxsize=1)
def _file_contract() -> str:
    # Image Docker, puis dépôt.
    for root in (Path("/app"), Path(__file__).resolve().parents[4]):
        if (root / _FILE).is_file():
            return (root / _FILE).read_text(encoding="utf-8")
    raise RuntimeError(f"contrat introuvable : {_FILE}")


@router.get("/contract")
def read_contract(
    _user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Le contrat écrit à la main, et non celui que FastAPI déduit du code.

    Le second décrirait aussi les routes internes, sur lesquelles personne ne doit s'appuyer.
    """
    site = public_origin()
    if site is None:
        contract: dict[str, Any] = json.loads(_file_contract())
        return contract
    contract = json.loads(_file_contract().replace(_EXAMPLE_SITE, site))
    contract["servers"] = [{"url": site, "description": "Ce site"}]
    return contract
