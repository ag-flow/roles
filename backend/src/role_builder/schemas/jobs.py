"""Schémas des travaux : soumission d'un lien et suivi (cadrage V3, décision 3)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from role_builder.schemas.callbacks import CallbackRequest, JobCallback
from role_builder.schemas.rate_limit import SetRateLimit
from role_builder.schemas.text import require_printable

JobStatus = Literal["in_progress", "succeeded", "completed_with_failures", "failed"]
VideoStatus = Literal["in_progress", "succeeded", "failed", "duplicate"]
VideoStep = Literal["waiting", "downloading", "audio_ready", "transcribing"]


def _web_address(value: str) -> str:
    """Complète le schéma et refuse tout autre que http(s).

    L'adresse est ensuite affichée comme un lien : `javascript://youtube.com/`
    porte un hôte accepté et s'exécuterait au clic.
    """
    if "://" not in value:
        return f"https://{value}"
    if not value.lower().startswith(("https://", "http://")):
        raise ValueError("l'adresse doit commencer par https://")
    return value


class SubmitJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
        AfterValidator(require_printable),
        AfterValidator(_web_address),
    ]
    callback: CallbackRequest | None = None


class SetPaceRequest(SetRateLimit):
    """Rythme de téléchargement d'une chaîne ; deux nuls le retirent."""


class JobCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    # Audio récupéré, transcription pas encore terminée.
    audio_ready: int
    succeeded: int
    failed: int
    # Écartées : la même vidéo est prise sur un autre réseau.
    duplicates: int


class Job(BaseModel):
    """Un lien soumis et son avancement."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    url: str
    platform: str
    # Titre de la vidéo quand le lien n'en désigne qu'une.
    title: str | None
    status: JobStatus
    # Vrai tant que la recherche des vidéos dure : leur liste s'allonge encore.
    searching: bool
    error: str | None
    counts: JobCounts
    # Rythme de téléchargement ; sans effet sur un lien d'une seule vidéo.
    rate_limit_jobs: int | None
    rate_limit_period_s: int | None
    # Au plus tôt, selon le rythme de la chaîne et du compte. None : aucune vidéo à
    # télécharger, chaîne précédente en cours, ou téléchargements suspendus le temps que les textes avancent.
    next_download_at: datetime | None = None
    # Vrai tant qu'une chaîne plus ancienne de la même plateforme n'est pas téléchargée.
    waiting_for_previous: bool = False
    created_at: datetime
    # None : le client n'a pas demandé à être rappelé.
    callback: JobCallback | None = None


class OriginalVideo(BaseModel):
    """Vidéo gardée à la place d'un doublon."""

    model_config = ConfigDict(extra="forbid")

    # Identifiant à donner à GET /api/results/{id}.
    id: UUID
    platform: str
    url: str
    transcribed: bool


class JobVideo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Identifiant à donner à GET /api/results/{id}.
    id: UUID
    url: str | None
    title: str | None
    duration_s: int | None
    status: VideoStatus
    step: VideoStep | None
    error: str | None
    # Service qui a produit le texte ; None tant que la vidéo n'est pas transcrite.
    transcribed_by: str | None = None
    # Compte qui l'a téléchargée ; None avant, sans compte, ou s'il a été révoqué.
    account_id: UUID | None = None
    # Prochaine vidéo du travail à être téléchargée ; une seule au plus.
    is_next: bool = False
    # Pour un doublon ; None si le travail de l'original a été purgé.
    original: OriginalVideo | None = None


class JobDetail(Job):
    videos: list[JobVideo]
