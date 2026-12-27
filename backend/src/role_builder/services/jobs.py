"""Travaux d'une personne : soumission d'un lien, suivi, relance, pause, reprise et purge."""

from __future__ import annotations

import asyncio
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import structlog

from role_builder.config import settings
from role_builder.db_helpers import credentials
from role_builder.db_helpers.job_purge import JobBusyError, db_purge_job
from role_builder.db_helpers.job_resume import db_list_paused_audios, db_resume_job
from role_builder.db_helpers.jobs import (
    db_get_job,
    db_list_jobs,
    db_list_videos,
    db_retry_job,
    db_set_pace,
)
from role_builder.schemas.callbacks import CallbackRequest, JobCallback
from role_builder.schemas.jobs import (
    Job,
    JobCounts,
    JobDetail,
    JobStatus,
    JobVideo,
    OriginalVideo,
    SetPaceRequest,
    VideoStep,
)
from role_builder.services.acquisition.admin import cancel_request
from role_builder.services.acquisition.errors import AcquisitionError
from role_builder.services.acquisition.result import ABANDONED, CANCELLED
from role_builder.services.acquisition.status_shape import derive_display_status
from role_builder.services.acquisition.submission import submit_acquisition
from role_builder.services.callbacks.target import seal
from role_builder.services.download_request import audio_prefix
from role_builder.services.transcription.transcriber import USD_PER_HOUR

log = structlog.get_logger(__name__)

_STEPS: dict[str, VideoStep] = {
    "downloading": "downloading",
    "audio_ready": "audio_ready",
    "queued_transcription": "audio_ready",
    "transcribing": "transcribing",
}


async def submit_job(
    url: str,
    *,
    user_id: UUID,
    username: str,
    tenant_id: UUID,
    now: datetime,
    callback: CallbackRequest | None = None,
    pool: asyncpg.Pool,
) -> Job:
    """Enregistre le lien et rend le travail, sans attendre son traitement."""
    submitted = await submit_acquisition(
        url=url,
        submitted_by=username,
        user_id=user_id,
        tenant_id=tenant_id,
        mode="auto",
        today=now.date(),
        callback_target=seal(callback) if callback else None,
        pool=pool,
    )
    return _job(await _require_job(submitted["id"], user_id=user_id, pool=pool))


async def retry_job(
    job_id: UUID, *, user_id: UUID, video_id: UUID | None = None, pool: asyncpg.Pool
) -> Job:
    """Relance ce qui a échoué, ou la seule vidéo `video_id`, avec le compte actuel."""
    row = await _require_job(job_id, user_id=user_id, pool=pool)
    # Relu et non repris du premier essai : ajouter un compte est souvent ce qui
    # manquait.
    account = await credentials.get_active_credential_for_platform(
        row["platform"], user_id=user_id, pool=pool
    )
    credentials_id = account["id"] if account else None
    if not await db_retry_job(
        job_id, credentials_id=credentials_id, video_id=video_id, pool=pool
    ):
        raise AcquisitionError("NOTHING_TO_RETRY", "nothing has failed in this job")
    return _job(await _require_job(job_id, user_id=user_id, pool=pool))


async def cancel_job(job_id: UUID, *, user_id: UUID, pool: asyncpg.Pool) -> Job:
    """Met en pause un travail en cours ; les textes déjà obtenus restent lisibles."""
    row = await _require_job(job_id, user_id=user_id, pool=pool)
    if _status(row)[0] != "in_progress":
        raise AcquisitionError("NOTHING_TO_CANCEL", "this job is already over")
    await cancel_request(row["request_key"], None, pool=pool)
    return _job(await _require_job(job_id, user_id=user_id, pool=pool))


async def resume_job(job_id: UUID, *, user_id: UUID, pool: asyncpg.Pool) -> Job:
    """Reprend un travail en pause, sans refaire ce qui est déjà obtenu."""
    await _require_job(job_id, user_id=user_id, pool=pool)
    audios = await db_list_paused_audios(job_id, pool=pool)
    kept = await asyncio.to_thread(_still_usable, audios)
    if not await db_resume_job(job_id, transcriptions=kept, pool=pool):
        raise AcquisitionError("NOTHING_TO_RESUME", "this job is not paused")
    return _job(await _require_job(job_id, user_id=user_id, pool=pool))


def _still_usable(audios: list[dict[str, Any]]) -> list[UUID]:
    # L'audio d'un travail en pause finit par être balayé. Sans lui, une demande déjà
    # faite se relit encore chez le service, avec la clé qui l'a payée.
    return [
        audio["id"]
        for audio in audios
        if audio["readable"] or Path(audio["audio_path"]).is_file()
    ]


async def purge_job(
    job_id: UUID, *, user_id: UUID, running: list[UUID], pool: asyncpg.Pool
) -> None:
    """Supprime pour toujours un travail fini ou en pause, textes et audios compris."""
    row = await _require_job(job_id, user_id=user_id, pool=pool)
    busy = AcquisitionError("JOB_BUSY", "this job still has work under way")
    if _status(row)[0] == "in_progress":
        raise busy
    try:
        source_id = await db_purge_job(
            job_id, user_id=user_id, running=running, usd_per_hour=USD_PER_HOUR, pool=pool
        )
    except JobBusyError as exc:
        raise busy from exc
    if source_id is not None:
        folder = Path(settings.audio_volume_dir) / audio_prefix(row["tenant_id"], source_id)
        await asyncio.to_thread(_file_drop_folder, folder)


def _file_drop_folder(folder: Path) -> None:
    try:
        shutil.rmtree(folder)
    except FileNotFoundError:
        return
    except OSError as exc:
        # Le travail est déjà supprimé : `audio_sweeper` finira par effacer ces fichiers.
        log.warning("job.purge_audio_left", folder=str(folder), error=str(exc))


async def set_pace(job_id: UUID, pace: SetPaceRequest, *, user_id: UUID, pool: asyncpg.Pool) -> Job:
    """Change le rythme d'une chaîne ; il vaut dès la vidéo suivante."""
    await db_set_pace(job_id, user_id=user_id, pool=pool, **pace.model_dump())
    return _job(await _require_job(job_id, user_id=user_id, pool=pool))


async def list_jobs(*, user_id: UUID, limit: int, pool: asyncpg.Pool) -> list[Job]:
    return [_job(row) for row in await db_list_jobs(user_id=user_id, limit=limit, pool=pool)]


async def get_job(job_id: UUID, *, user_id: UUID, pool: asyncpg.Pool) -> JobDetail:
    row = await _require_job(job_id, user_id=user_id, pool=pool)
    videos = await db_list_videos(row["source_id"], pool=pool)
    abandoned = ABANDONED.get(row["status"])
    return JobDetail(
        **_job(row).model_dump(), videos=[_video(v, abandoned=abandoned) for v in videos]
    )


async def _require_job(job_id: UUID, *, user_id: UUID, pool: asyncpg.Pool) -> dict[str, Any]:
    row = await db_get_job(job_id, user_id=user_id, pool=pool)
    if row is None:
        raise AcquisitionError("UNKNOWN_JOB", f"no job {str(job_id)!r}")
    return row


def _job(row: dict[str, Any]) -> Job:
    status, error = _status(row)
    return Job(
        id=row["id"],
        url=row["url"],
        platform=row["platform"],
        # La première vidéo trouvée d'une chaîne ne lui donne pas son titre.
        title=row["only_title"] if row["search_completed"] else None,
        status=status,
        searching=row["status"] == "discovering",
        error=error,
        counts=JobCounts(
            total=row["total"],
            audio_ready=row["audio_ready"],
            succeeded=row["transcribed"],
            failed=row["failed"],
            duplicates=row["duplicates"],
        ),
        rate_limit_jobs=row["rate_limit_jobs"],
        rate_limit_period_s=row["rate_limit_period_s"],
        next_download_at=row["next_download_at"],
        waiting_for_previous=row["waiting_for_previous"],
        created_at=row["created_at"],
        callback=_callback(row),
    )


def _callback(row: dict[str, Any]) -> JobCallback | None:
    if row["callback_status"] is None:
        return None
    return JobCallback(
        status=row["callback_status"],
        attempts=row["callback_attempts"],
        next_attempt_at=row["callback_next_attempt_at"],
        last_error=row["callback_last_error"],
    )


def is_over(row: dict[str, Any]) -> bool:
    """Vrai si le travail est allé au bout, réussi ou non ; une pause n'est pas une fin."""
    return _shown(row) in ("completed", "partially_failed", "failed")


def _shown(row: dict[str, Any]) -> str:
    counts = {"transcribed": row["transcribed"], "failed": row["failed"]}
    # Un doublon attend le texte de son original : dit fini avant, le travail se rouvrirait.
    counts["duplicates"] = row["duplicates"] - row["unsettled"]
    return derive_display_status(row["status"], counts, selected_total=row["selected"])


def _status(row: dict[str, Any]) -> tuple[JobStatus, str | None]:
    shown = _shown(row)
    if shown == "cancelled":
        return "failed", CANCELLED
    if shown == "failed":
        return "failed", row["discover_error"]
    if shown == "completed":
        return "succeeded", None
    if shown == "partially_failed":
        # Un lien vers une seule vidéo EST cette vidéo : son échec est celui du
        # travail. Sur une chaîne, `failed` ne vise que l'énumération.
        if row["total"] == 1:
            return "failed", row["only_error"]
        return "completed_with_failures", None
    return "in_progress", None


def _video(row: dict[str, Any], *, abandoned: str | None) -> JobVideo:
    common = {key: row[key] for key in ("id", "url", "title", "duration_s", "account_id")}
    if row["status"] == "transcribed":
        return JobVideo(
            **common,
            status="succeeded",
            step=None,
            error=None,
            transcribed_by=row["transcribed_by"],
        )
    if row["status"] == "failed":
        return JobVideo(**common, status="failed", step=None, error=row["error"])
    if row["status"] == "duplicate":
        return JobVideo(
            **common, status="duplicate", step=None, error=None, original=_original(row)
        )
    if row["status"] == "pending_download" and not row["downloading"]:
        # Le compte d'un essai précédent : le prochain ne sera pas forcément le même.
        common["account_id"] = None
    if abandoned:
        return JobVideo(**common, status="failed", step=None, error=abandoned)
    step = "downloading" if row["downloading"] else _STEPS.get(row["status"], "waiting")
    return JobVideo(
        **common, status="in_progress", step=step, error=None, is_next=row["is_next"]
    )


def _original(row: dict[str, Any]) -> OriginalVideo | None:
    if row["original_id"] is None:
        return None
    return OriginalVideo(
        id=row["original_id"],
        platform=row["original_platform"],
        url=row["original_url"],
        transcribed=row["original_transcribed"],
    )
