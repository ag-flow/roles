"""Outils MCP de consommation : lister les vidéos d'une personne, lire leurs textes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field

from role_builder.db import db_pool
from role_builder.mcp_server.tools import MCPContext, caller_of
from role_builder.schemas.library import LibraryStatus, PlatformName
from role_builder.services import library
from role_builder.services.acquisition.errors import AcquisitionError

MAX_KEYS = 500


async def list_videos(
    ctx: MCPContext,
    creator: Annotated[
        str | None,
        # Vide ou réduit à « @ », il ne filtrerait rien et rendrait les vidéos de tous.
        Field(
            max_length=200, pattern=r"[^@\s]", description="Un seul producteur, ex. clea_ux"
        ),
    ] = None,
    platform: Annotated[PlatformName | None, Field(description="Une seule plateforme")] = None,
    status: Annotated[LibraryStatus | None, Field(description="Un seul état")] = None,
    cursor: Annotated[
        str | None, Field(max_length=2000, description="`next_cursor` de la page précédente")
    ] = None,
) -> dict[str, Any]:
    """Liste les vidéos envoyées par la personne, par producteur puis par plateforme.

    Chaque vidéo porte son adresse, sa date, son `status` et sa `key`, à donner à roles__get_results.
    `status` : `in_progress`, `succeeded` (texte à lire), `failed` (raison dans `error`,
    `CANCELLED` si le travail est en pause) `expired` (texte effacé)
    ou `duplicate` (même vidéo prise sur un autre réseau : lire la clé `duplicate_of`). Sans `key`, le lien
    n'a encore donné aucune vidéo. `creator` null : producteur inconnu.
    Pages de 100 vidéos : redonner `next_cursor` dans `cursor`, avec les mêmes filtres ; null à
    la fin. `counts` compte toutes les vidéos demandées, pas seulement celles de la page.
    """
    try:
        page = await library.list_videos(
            user_id=caller_of(ctx).user_id,
            creator=creator,
            platform=platform,
            status=status,
            cursor=cursor,
            now=datetime.now(UTC),
            pool=db_pool.pool,
        )
    except AcquisitionError as exc:
        raise ToolError(f"{exc.code}: {exc.message}") from exc
    return page.model_dump(mode="json")


async def get_results(
    keys: Annotated[
        list[UUID],
        Field(min_length=1, max_length=MAX_KEYS, description="`key` de roles__list_videos"),
    ],
    ctx: MCPContext,
    timestamps: Annotated[
        bool, Field(description="Une phrase par ligne, précédée de son [h:mm:ss]")
    ] = False,
    offset: Annotated[int, Field(ge=0, description="`next_offset` du bloc précédent")] = 0,
) -> dict[str, Any]:
    """Lit les textes de plusieurs vidéos, par blocs de 10, dans l'ordre des clés.

    Pour la suite, redonner les mêmes `keys` avec `next_offset` dans `offset` ; il est null à la
    fin. Un bloc est plus court quand les textes sont longs. `caption` est la légende
    ou la description publiée avec la vidéo. Une vidéo sans texte est rendue avec son `status`, `unknown` si la clé n'existe pas, sans gêner les autres.
    """
    block = await library.read_texts(
        keys,
        user_id=caller_of(ctx).user_id,
        timestamps=timestamps,
        offset=offset,
        now=datetime.now(UTC),
        pool=db_pool.pool,
    )
    return block.model_dump(mode="json")
