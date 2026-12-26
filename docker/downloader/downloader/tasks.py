"""Les deux tâches du service, sous forme de flux d'événements.

Contrat : docs/specs/03-scrapers.md. Le dernier événement est toujours
`_exit` ; un flux qui s'arrête sans lui est une tâche interrompue.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import partial
from pathlib import Path
from typing import Any

import structlog

from downloader import instagram_account, web_file
from downloader.details import describe
from downloader.models import TaskRequest
from downloader.platforms import PLATFORMS
from downloader.platforms.base import Platform
from downloader.runner import (
    CookiesError,
    OnLine,
    Result,
    cookies_args,
    run_gallery_dl,
    run_yt_dlp,
)

log = structlog.get_logger(__name__)

Event = dict[str, Any]
Tool = Callable[[list[str], OnLine | None], Awaitable[Result]]
# Vidéos lues dans un morceau de la réponse de l'outil.
Parse = Callable[[str], list[Event]]

# Rythme des signes de vie : l'appelant distingue ainsi un long téléchargement
# d'un service muet, et son départ est remarqué à la prochaine écriture.
HEARTBEAT_S = 20.0
TIMEOUT_S = 3600.0
# Les vidéos trouvées partent par lots : une par une, une grosse chaîne coûterait
# à l'appelant une écriture en base par vidéo.
FOUND_EVERY_S = 2.0

_OK, _FAILED, _ITEM_FAILED = 0, 2, 3
# Son attendu par les services de transcription : mono, 16 kHz, léger à envoyer.
_AUDIO_ARGS = "ExtractAudio:-ac 1 -ar 16000 -b:a 32k"


async def run(request: TaskRequest, *, audio_dir: Path) -> AsyncIterator[Event]:
    """Exécute la tâche demandée."""
    started = time.monotonic()
    yield {"type": "started", "task_id": request.task_id}
    steps = _discover(request) if request.command == "discover" else _download(request, audio_dir)
    returncode = _OK
    async for event in steps:
        if event["type"] in ("error", "item_failed"):
            returncode = _FAILED if event["type"] == "error" else _ITEM_FAILED
        yield event
    log.info(
        "task.finished",
        task_id=request.task_id,
        platform=request.platform,
        command=request.command,
        returncode=returncode,
        seconds=round(time.monotonic() - started, 1),
    )
    yield {"type": "_exit", "returncode": returncode}


def _yt_dlp(
    request: TaskRequest, args: list[str], parse: Parse | None = None
) -> AsyncIterator[Event | Result]:
    extractors = ["--ies", PLATFORMS[request.platform].extractors]
    # `--` : une adresse ne doit jamais être lue comme une option.
    return _supervise(request, run_yt_dlp, [*extractors, *args, "--", request.url], parse)


async def _supervise(
    request: TaskRequest, tool: Tool, args: list[str], parse: Parse | None = None
) -> AsyncIterator[Event | Result]:
    """Rend des signes de vie pendant que l'outil travaille, puis son résultat.

    Avec `parse`, les vidéos trouvées sont annoncées en chemin. Ce n'est qu'un
    aperçu : le résultat les porte toutes.
    """
    cookies = request.cookies_b64.get_secret_value() if request.cookies_b64 else None
    deadline = time.monotonic() + TIMEOUT_S
    lines: list[str] = []
    pause = min(FOUND_EVERY_S, HEARTBEAT_S) if parse else HEARTBEAT_S
    last_sign = time.monotonic()
    try:
        with cookies_args(cookies) as cookie_options:
            process = asyncio.ensure_future(
                tool([*cookie_options, *args], lines.append if parse else None)
            )
            try:
                while not process.done():
                    if time.monotonic() > deadline:
                        yield Result(returncode=1, stdout="", reason="délai dépassé")
                        return
                    await asyncio.wait({process}, timeout=pause)
                    if process.done():
                        break
                    if parse and (found := _preview(parse, lines)):
                        yield {"type": "found", "items": found}
                    elif time.monotonic() - last_sign >= HEARTBEAT_S:
                        yield {"type": "progress", "item_id": request.item_id, "phase": "running"}
                    else:
                        continue
                    last_sign = time.monotonic()
                yield process.result()
            finally:
                process.cancel()
                await asyncio.gather(process, return_exceptions=True)
    except CookiesError as exc:
        yield Result(returncode=1, stdout="", reason=str(exc))


def _preview(parse: Parse, lines: list[str]) -> list[Event]:
    """Vidéos des lignes reçues depuis le dernier passage."""
    received = "\n".join(lines)
    lines.clear()
    try:
        return parse(received)
    except instagram_account.ListingError:
        # L'erreur est aussi dans le résultat final, qui la rapportera.
        return []


async def _discover(request: TaskRequest) -> AsyncIterator[Event]:
    if request.platform == "instagram" and (name := instagram_account.account_name(request.url)):
        async for event in _discover_instagram_account(request, name):
            yield event
        return
    if request.platform == "web":
        yield _discovered([web_file.describe_link(request.url)])
        return
    platform = PLATFORMS[request.platform]
    args = [
        "--flat-playlist",
        # Une vidéo ouverte depuis une playlist porte l'adresse des deux : sans
        # cette option, coller son lien prendrait toute la playlist.
        "--no-playlist",
        "--dump-json",
        # Écrit chaque vidéo dès qu'elle est lue, sans attendre la fin de la liste.
        "--lazy-playlist",
        *platform.listing_options,
    ]
    parse = partial(_parse_items, platform=platform)
    async for step in _yt_dlp(request, args, parse):
        if not isinstance(step, Result):
            yield step
        elif step.returncode != 0:
            yield {"type": "error", "error": step.reason}
        else:
            yield _discovered(parse(step.stdout))


async def _discover_instagram_account(request: TaskRequest, name: str) -> AsyncIterator[Event]:
    if request.cookies_b64 is None:
        yield {"type": "error", "error": instagram_account.LOGIN_REQUIRED}
        return
    args = instagram_account.listing_args(name)
    async for step in _supervise(
        request, run_gallery_dl, args, instagram_account.parse_videos
    ):
        if not isinstance(step, Result):
            yield step
            continue
        try:
            # Avant le code de sortie : l'erreur écrite dans la liste est plus parlante.
            videos = instagram_account.parse_videos(step.stdout)
        except instagram_account.ListingError as exc:
            yield {"type": "error", "error": str(exc)}
            continue
        # Interrompu sans avoir rien pu écrire, l'outil laisse une liste tronquée.
        yield {"type": "error", "error": step.reason} if step.reason else _discovered(videos)


def _discovered(items: list[Event]) -> Event:
    if not items:
        return {"type": "error", "error": "aucune vidéo trouvée à cette adresse"}
    return {"type": "discovered", "total": len(items), "items": items}


def _parse_items(stdout: str, *, platform: Platform) -> list[Event]:
    items = []
    for line in stdout.splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        # Une entrée de liste porte l'adresse de la vidéo dans `url` ; une vidéo
        # seule y porte celle, provisoire, du fichier.
        is_listed = entry.get("_type") == "url"
        duration = entry.get("duration")
        items.append(
            {
                "id": entry.get("id"),
                "url": entry.get("url" if is_listed else "webpage_url"),
                "title": entry.get("title"),
                "duration_s": int(duration) if duration is not None else None,
                "thumbnail_url": entry.get("thumbnail"),
                **describe(entry, platform),
            }
        )
    return items


async def _download(request: TaskRequest, audio_dir: Path) -> AsyncIterator[Event]:
    # Le créer masquerait un volume non monté : l'audio partirait avec le conteneur.
    if not audio_dir.is_dir():  # noqa: ASYNC240
        yield {"type": "error", "error": "volume audio absent du téléchargeur"}
        return
    folder = audio_dir / str(request.prefix)
    # Fichiers locaux, opérations instantanées : les déporter dans un thread
    # n'apporterait rien ici.
    folder.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
    # Dossier de travail sur le MÊME volume : le renommage final est atomique, et
    # un échec ne touche jamais l'audio d'un passage précédent.
    workdir = Path(tempfile.mkdtemp(prefix=".partiel-", dir=folder))
    if request.platform == "web":
        steps = _supervise(request, web_file.obtain, [request.url, str(workdir)])
    else:
        steps = _yt_dlp(request, _download_args(request, workdir))
    try:
        async for step in steps:
            if isinstance(step, Result):
                event = _store(request, step, workdir / "audio.mp3", folder)
                # Même en échec : une vidéo sans son a encore sa légende.
                yield event | _read_details(workdir, request)
            else:
                yield step
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _download_args(request: TaskRequest, workdir: Path) -> list[str]:
    return [
        # Rythme d'un humain : enchaînées sans pause, les vidéos d'une chaîne
        # feraient bloquer l'adresse du serveur par la plateforme.
        "--sleep-interval",
        "3",
        "--max-sleep-interval",
        "10",
        "--no-playlist",
        # Un direct ne se termine pas : il occuperait le service sans fin.
        # L'identifiant désigne la bonne vidéo d'une publication Instagram qui en
        # contient plusieurs : elles partagent toutes la même adresse.
        "--match-filters",
        f"!is_live & id='{request.item_id}'",
        "-f",
        PLATFORMS[request.platform].audio_format,
        # La fiche de la vidéo : la liste d'une chaîne YouTube n'a ni description ni date exacte.
        "--write-info-json",
        "-x",
        "--audio-format",
        "mp3",
        "--postprocessor-args",
        _AUDIO_ARGS,
        "-o",
        str(workdir / "audio.%(ext)s"),
    ]


def _read_details(workdir: Path, request: TaskRequest) -> Event:
    if request.platform == "web":
        details = web_file.read_details(workdir)
        return {"details": details} if details else {}
    try:
        entry = json.loads((workdir / "audio.info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # Un complément : son absence ne doit pas perdre l'audio obtenu.
        return {}
    return {"details": describe(entry, PLATFORMS[request.platform])}


def _store(request: TaskRequest, result: Result, produced: Path, folder: Path) -> Event:
    reason = result.reason
    if not reason and not produced.is_file():
        reason = "aucun audio obtenu (vidéo en direct ou indisponible)"
    if reason:
        return {"type": "item_failed", "item_id": request.item_id, "error": reason}
    final = folder / f"{request.item_id}.mp3"
    produced.replace(final)
    return {
        "type": "item_done",
        "item_id": request.item_id,
        "audio_path": str(final),
        "metadata": {"size_bytes": final.stat().st_size, "format": "mp3"},
    }
