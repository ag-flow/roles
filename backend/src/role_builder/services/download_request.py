"""Construction de la demande adressée au téléchargeur pour un scraping_job."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg
import structlog

from role_builder.db_helpers import source_items
from role_builder.db_helpers.account_calls import db_forget_account
from role_builder.db_helpers.credentials import get_cookies_b64, get_credential_by_id
from role_builder.services.secret_store import get_secret_store

log = structlog.get_logger(__name__)


class RequestError(Exception):
    """Le job ne porte pas de quoi construire une demande."""


def audio_prefix(tenant_id: UUID, source_id: UUID) -> str:
    """Dossier des audios d'un travail, dans le volume partagé avec le téléchargeur."""
    return f"{tenant_id}/v2/{source_id}/"


async def build_request(
    job: dict[str, Any], source: dict[str, Any], *, pool: asyncpg.Pool
) -> dict[str, Any]:
    """Demande d'énumération (`discover`) ou d'audio (`download`)."""
    request: dict[str, Any] = {
        "task_id": str(job["id"]),
        "platform": source["platform"],
        "command": job["command"],
        "url": source["url"],
    }
    if job["command"] == "download":
        item = await source_items.get_by_id(job["source_item_id"], pool=pool)
        # L'adresse n'est pas reconstruite depuis l'identifiant : TikTok y met
        # le nom du compte, et un Short n'a pas la forme d'une vidéo.
        if item is None or not item["url"]:
            raise RequestError("adresse de la vidéo inconnue : soumettre à nouveau la source")
        request["url"] = item["url"]
        request["item_id"] = item["platform_item_id"]
        request["prefix"] = audio_prefix(job["tenant_id"], source["id"])
    cookies = await _resolve_cookies(job, source["platform"], pool=pool)
    if cookies:
        request["cookies_b64"] = cookies
    return request


async def _resolve_cookies(job: dict[str, Any], platform: str, *, pool: asyncpg.Pool) -> str:
    """Cookies du compte dont c'est le tour, sinon ceux de l'instance ; vide sans compte."""
    credential_id = job.get("credentials_id")
    credential = (
        await get_credential_by_id(credential_id, pool=pool) if credential_id is not None else None
    )
    if credential is not None and credential.get("secret_id") is not None:
        value = await get_secret_store().read_secret_by_id(
            secret_id=credential["secret_id"], user_id=credential["user_id"], pool=pool
        )
        if value:
            return value
        # Repli VOLONTAIRE : une vidéo publique se télécharge sans le compte.
        log.warning(
            "download_request.account_secret_unreadable",
            credentials_id=str(credential_id),
            platform=platform,
        )
        await db_forget_account(job["id"], pool=pool)
    return get_cookies_b64(platform)
