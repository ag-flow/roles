"""Envoyer un lien et suivre un travail, au nom de la personne dont la clé est présentée."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

import structlog
from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field

from role_builder.auth.dependencies import CurrentUser
from role_builder.db import db_pool
from role_builder.schemas.callbacks import CallbackRequest
from role_builder.schemas.jobs import SubmitJobRequest
from role_builder.services import jobs
from role_builder.services.acquisition import result
from role_builder.services.acquisition.errors import AcquisitionError

log = structlog.get_logger(__name__)

# Une chaîne peut compter des milliers de vidéos : rendues d'un coup, elles
# rempliraient à elles seules la mémoire de travail de l'agent qui lit.
PAGE_SIZE = 100

MCPContext = Context[Any, Any, Any]


def caller_of(ctx: MCPContext) -> CurrentUser:
    # Posé par MCPAuthMiddleware ; son absence doit échouer, pas donner un accès.
    caller: CurrentUser = ctx.request_context.request.state.caller
    return caller


async def submit_job(
    url: Annotated[str, Field(description="Adresse https d'une vidéo, d'une chaîne ou d'un fichier vidéo")],
    ctx: MCPContext,
    callback: Annotated[
        CallbackRequest | None,
        Field(description="Être prévenu de la fin du travail par un appel HTTP ; facultatif"),
    ] = None,
) -> dict[str, Any]:
    """Envoie une vidéo, une chaîne ou un compte à transcrire (YouTube, Instagram, TikTok).

    Accepte aussi le lien direct d'un fichier vidéo hébergé sur un site (.mp4, .m4v, .mpeg, .mpg,
    .mov, .webm ; plateforme `web`) : l'adresse du fichier, pas celle de la page qui le montre.
    Rend aussitôt le travail, sans attendre la transcription. Son `id` se suit avec
    roles__get_result. Une chaîne est prise en entier, une vidéo toutes les 5 minutes, et
    chaque transcription est payée par la clé de la personne.

    `callback` : adresse appelée en POST, sans contenu, une fois le travail entier terminé, réussi
    ou non. `{id}` y devient l'id du travail. Sans réponse 200, l'appel est refait pendant 8 h 31.
    """
    caller = caller_of(ctx)
    try:
        job = await jobs.submit_job(
            SubmitJobRequest(url=url).url,
            user_id=caller.user_id,
            username=caller.username,
            tenant_id=caller.tenant_id,
            now=datetime.now(UTC),
            callback=callback,
            pool=db_pool.pool,
        )
    except AcquisitionError as exc:
        raise ToolError(f"{exc.code}: {exc.message}") from exc
    log.info("job.submitted", job_id=str(job.id), platform=job.platform, via="mcp")
    return job.model_dump(mode="json")


async def get_result(
    id: Annotated[UUID, Field(description="id d'un travail, ou d'une de ses vidéos")],
    ctx: MCPContext,
    offset: Annotated[int, Field(ge=0, description="Reprendre la liste des vidéos ici")] = 0,
) -> dict[str, Any]:
    """Lit un travail ou une vidéo.

    Pour un travail : son `status`, le compte de ses vidéos et leur liste, par pages de 100
    (`next_offset` à redonner dans `offset`, null à la fin) ; tant que `searching` est vrai, cette
    liste s'allonge encore. Pour une vidéo : son `status` et,
    une fois `succeeded`, son texte dans `result.segments`, lisible jusqu'à `expires_at`.
    `duplicate` : même vidéo prise sur un autre réseau, à lire avec l'id `duplicate_of`.
    """
    caller = caller_of(ctx)
    try:
        job = await jobs.get_job(id, user_id=caller.user_id, pool=db_pool.pool)
    except AcquisitionError:
        return await _get_video(id, caller)
    end = offset + PAGE_SIZE
    page = job.model_copy(update={"videos": job.videos[offset:end]})
    next_offset = end if end < len(job.videos) else None
    return {**page.model_dump(mode="json"), "next_offset": next_offset}


async def _get_video(video_id: UUID, caller: CurrentUser) -> dict[str, Any]:
    try:
        video = await result.get_result(
            video_id,
            tenant_id=caller.tenant_id,
            user_id=caller.user_id,
            now=datetime.now(UTC),
            pool=db_pool.pool,
        )
    except AcquisitionError as exc:
        if exc.code == "UNKNOWN_ITEM":
            raise ToolError(f"UNKNOWN_ID: aucun travail ni vidéo {str(video_id)!r}") from exc
        raise ToolError(f"{exc.code}: {exc.message}") from exc
    return video.model_dump(mode="json")
