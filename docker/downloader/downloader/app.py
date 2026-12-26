"""API interne du téléchargeur.

Sans authentification, VOLONTAIREMENT : le service n'est joint que par le
backend, sur un réseau Docker qui leur est réservé, et ne publie aucun port.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse

from downloader import runner, tasks, updater, web_file
from downloader.models import TaskRequest

structlog.configure(
    processors=[
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        # Accents lisibles : ce journal se lit à l'œil dans Komodo.
        structlog.processors.JSONRenderer(ensure_ascii=False),
    ]
)

log = structlog.get_logger(__name__)


def _remove_leftovers(audio_dir: Path) -> None:
    """Efface les dossiers de travail d'un service tué en route, avant toute tâche."""
    for folder in audio_dir.glob("*/v2/*/.partiel-*"):
        shutil.rmtree(folder, ignore_errors=True)


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Un réglage illisible arrête le démarrage, plutôt que chaque téléchargement.
    web_file.max_megabytes()
    await asyncio.to_thread(_remove_leftovers, _audio_dir())
    folder = os.environ.get("YT_DLP_DIR")
    if not folder:
        # Sans dossier conservé, la version adoptée disparaîtrait au redéploiement.
        log.warning("yt_dlp.updates_disabled", reason="YT_DLP_DIR absent")
        yield
        return
    await updater.activate(Path(folder))
    weekly = asyncio.create_task(updater.run_weekly(Path(folder)))
    try:
        yield
    finally:
        weekly.cancel()
        await asyncio.gather(weekly, return_exceptions=True)


app = FastAPI(
    title="roles-downloader",
    lifespan=_lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


def _audio_dir() -> Path:
    return Path(os.environ["AUDIO_VOLUME_DIR"])


@app.exception_handler(RequestValidationError)
async def _refuse(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # La réponse par défaut recopie la saisie, donc les cookies.
    detail = [{"loc": error["loc"], "msg": error["msg"]} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.get("/health")
def health() -> dict[str, str]:
    """Prêt à télécharger : yt-dlp présent et volume audio accessible en écriture."""
    if not os.access(_audio_dir(), os.W_OK):
        raise HTTPException(status_code=503, detail="volume audio inaccessible en écriture")
    return {"status": "ok", "yt_dlp": runner.active.version}


@app.post("/tasks")
async def run_task(request: TaskRequest) -> StreamingResponse:
    """Exécute une tâche et rend ses événements, un objet JSON par ligne."""

    async def lines() -> AsyncIterator[str]:
        async for event in tasks.run(request, audio_dir=_audio_dir()):
            yield json.dumps(event) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")
