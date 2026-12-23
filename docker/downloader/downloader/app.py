"""API interne du téléchargeur.

Sans authentification, VOLONTAIREMENT : le service n'est joint que par le
backend, sur un réseau Docker qui leur est réservé, et ne publie aucun port.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from importlib.metadata import version
from pathlib import Path

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse

from downloader import tasks
from downloader.models import TaskRequest

structlog.configure(
    processors=[
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer(),
    ]
)

app = FastAPI(title="roles-downloader", docs_url=None, redoc_url=None, openapi_url=None)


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
    return {"status": "ok", "yt_dlp": version("yt-dlp")}


@app.post("/tasks")
async def run_task(request: TaskRequest) -> StreamingResponse:
    """Exécute une tâche et rend ses événements, un objet JSON par ligne."""

    async def lines() -> AsyncIterator[str]:
        async for event in tasks.run(request, audio_dir=_audio_dir()):
            yield json.dumps(event) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")
