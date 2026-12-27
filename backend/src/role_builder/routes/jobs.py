"""Travaux : soumettre un lien, le suivre, le relancer, le mettre en pause (session ou clé d'API).

La purge, définitive, est réservée à la session.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from role_builder.auth.dependencies import CurrentUser, get_api_caller, get_current_user
from role_builder.db import db_pool
from role_builder.schemas.jobs import Job, JobDetail, SetPaceRequest, SubmitJobRequest
from role_builder.services.acquisition.errors import AcquisitionError
from role_builder.services.jobs import (
    cancel_job,
    get_job,
    list_jobs,
    purge_job,
    resume_job,
    retry_job,
    set_pace,
    submit_job,
)

router = APIRouter()
log = structlog.get_logger(__name__)

Caller = Annotated[CurrentUser, Depends(get_api_caller)]


@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
async def submit(request: SubmitJobRequest, user: Caller) -> Job:
    """Soumet une vidéo ou une chaîne ; rend le travail sans attendre."""
    try:
        job = await submit_job(
            request.url,
            user_id=user.user_id,
            username=user.username,
            tenant_id=user.tenant_id,
            now=datetime.now(UTC),
            callback=request.callback,
            pool=db_pool.pool,
        )
    except AcquisitionError as exc:
        raise HTTPException(status_code=400, detail=exc.to_dict()["error"]) from exc
    log.info("job.submitted", job_id=str(job.id), platform=job.platform, user_id=str(user.user_id))
    return job


@router.get("/jobs")
async def list_mine(user: Caller, limit: Annotated[int, Query(ge=1, le=100)] = 50) -> list[Job]:
    """Travaux de l'appelant, du plus récent au plus ancien."""
    return await list_jobs(user_id=user.user_id, limit=limit, pool=db_pool.pool)


@router.get("/jobs/{job_id}")
async def read(job_id: UUID, user: Caller) -> JobDetail:
    """Un travail et l'avancement de chacune de ses vidéos."""
    try:
        return await get_job(job_id, user_id=user.user_id, pool=db_pool.pool)
    except AcquisitionError as exc:
        raise HTTPException(status_code=404, detail=exc.to_dict()["error"]) from exc


@router.delete("/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def purge(
    job_id: UUID,
    request: Request,
    # Ni clé ni jeton : un programme ne doit pas pouvoir effacer des textes payés.
    user: Annotated[CurrentUser, Depends(get_current_user)],
) -> None:
    """Supprime pour toujours un travail fini ou en pause, avec ses textes et ses audios."""
    transcriber = getattr(request.app.state, "transcriber", None)
    try:
        await purge_job(
            job_id,
            user_id=user.user_id,
            running=transcriber.running_jobs if transcriber else [],
            pool=db_pool.pool,
        )
    except AcquisitionError as exc:
        code = 409 if exc.code == "JOB_BUSY" else 404
        raise HTTPException(status_code=code, detail=exc.to_dict()["error"]) from exc
    log.info("job.purged", job_id=str(job_id), user_id=str(user.user_id))


@router.patch("/jobs/{job_id}")
async def change_pace(job_id: UUID, request: SetPaceRequest, user: Caller) -> Job:
    """Règle le rythme de téléchargement d'une chaîne."""
    try:
        job = await set_pace(job_id, request, user_id=user.user_id, pool=db_pool.pool)
    except AcquisitionError as exc:
        raise HTTPException(status_code=404, detail=exc.to_dict()["error"]) from exc
    log.info("job.pace_changed", job_id=str(job_id), **request.model_dump())
    return job


@router.post("/jobs/{job_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry(job_id: UUID, user: Caller) -> Job:
    """Relance un lien refusé, ou les seules vidéos en échec d'un travail."""
    return await _retry(job_id, None, user)


@router.post("/jobs/{job_id}/videos/{video_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_video(job_id: UUID, video_id: UUID, user: Caller) -> Job:
    """Relance une seule vidéo en échec, qui passe avant les autres."""
    return await _retry(job_id, video_id, user)


async def _retry(job_id: UUID, video_id: UUID | None, user: CurrentUser) -> Job:
    try:
        job = await retry_job(job_id, user_id=user.user_id, video_id=video_id, pool=db_pool.pool)
    except AcquisitionError as exc:
        code = 409 if exc.code == "NOTHING_TO_RETRY" else 404
        raise HTTPException(status_code=code, detail=exc.to_dict()["error"]) from exc
    log.info(
        "job.retried",
        job_id=str(job_id),
        video_id=str(video_id) if video_id else None,
        user_id=str(user.user_id),
    )
    return job


@router.post("/jobs/{job_id}/cancel")
async def cancel(job_id: UUID, user: Caller) -> Job:
    """Met en pause un travail en cours, sans effacer les textes déjà obtenus."""
    try:
        job = await cancel_job(job_id, user_id=user.user_id, pool=db_pool.pool)
    except AcquisitionError as exc:
        # ALREADY_CANCELLED : un autre appel l'a arrêté entre la lecture et l'arrêt.
        code = 409 if exc.code in ("NOTHING_TO_CANCEL", "ALREADY_CANCELLED") else 404
        raise HTTPException(status_code=code, detail=exc.to_dict()["error"]) from exc
    log.info("job.cancelled", job_id=str(job_id), user_id=str(user.user_id))
    return job


@router.post("/jobs/{job_id}/resume", status_code=status.HTTP_202_ACCEPTED)
async def resume(job_id: UUID, user: Caller) -> Job:
    """Reprend un travail en pause là où il en était."""
    try:
        job = await resume_job(job_id, user_id=user.user_id, pool=db_pool.pool)
    except AcquisitionError as exc:
        code = 409 if exc.code == "NOTHING_TO_RESUME" else 404
        raise HTTPException(status_code=code, detail=exc.to_dict()["error"]) from exc
    log.info("job.resumed", job_id=str(job_id), user_id=str(user.user_id))
    return job
