"""Transcrit les audios en attente, avec la clé de la personne qui a soumis le travail.

Dans le backend et non dans un conteneur : ce n'est qu'un appel web, et le
backend a déjà la base, l'audio et les clés chiffrées, qui n'en sortent donc pas.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import structlog

from role_builder.config import settings
from role_builder.db_helpers import transcription_keys as keys
from role_builder.db_helpers import transcription_launches as launches
from role_builder.db_helpers import transcription_outcomes as outcomes
from role_builder.db_helpers import transcription_queue as queue
from role_builder.services.secret_store import get_secret_store
from role_builder.services.transcription import assemblyai, deepgram, openai_whisper
from role_builder.services.transcription.errors import (
    KeyExhaustedError,
    KeyRefusedError,
    KeyUnreadableError,
    ProviderError,
    ProviderJobLostError,
    ProviderUnavailableError,
    TranscriptionFailedError,
)
from role_builder.services.transcription.paid_write import (
    PaidWorkLostError,
    Write,
    db_insist,
    db_once,
    may_pass,
)

log = structlog.get_logger(__name__)

# Un service rend soit un identifiant, à relire plus tard, soit le transcript
# directement ; `on_started` reçoit alors None.
PROVIDERS = {provider.NAME: provider for provider in (assemblyai, deepgram, openai_whisper)}
IDLE_S = 2.0
# Attentes de 1, 2, 4, 8 et 16 minutes : une demi-heure de panne est absorbée.
MAX_ATTEMPTS = 6
_FIRST_DELAY_S = 60
_UNREADABLE_KEY_DELAY_S = 300
# Plus d'un mois : une clé au plafond redevient utilisable le mois suivant.
MAX_WAIT_DAYS = 35
USD_PER_HOUR = {name: provider.MAX_USD_PER_HOUR for name, provider in PROVIDERS.items()}


class Transcriber:
    """Une instance par backend, qui doit rester unique (cf. `db_requeue_orphans`)."""

    def __init__(self, *, pool: asyncpg.Pool) -> None:
        self._pool = pool
        self._running: dict[UUID, asyncio.Task[None]] = {}

    @property
    def running_jobs(self) -> list[UUID]:
        """Transcriptions en cours, celles d'un travail mis en pause comprises."""
        return list(self._running)

    async def run_loop(self, stop: asyncio.Event) -> None:
        log.info("transcriber.loop_start")
        try:
            while not stop.is_set():
                try:
                    await self.start_ready_jobs()
                except Exception:  # noqa: BLE001 — la boucle survit à une base absente
                    log.exception("transcriber.loop_error")
                try:
                    await asyncio.wait_for(stop.wait(), timeout=IDLE_S)
                except TimeoutError:
                    continue
        finally:
            # Interrompues sans attendre : elles reprennent au prochain
            # démarrage, là où elles en étaient chez le service distant.
            for task in list(self._running.values()):
                task.cancel()
            await asyncio.gather(*self._running.values(), return_exceptions=True)
            log.info("transcriber.loop_stop")

    async def start_ready_jobs(self) -> None:
        orphans = await queue.db_requeue_orphans(list(self._running), pool=self._pool)
        if orphans:
            log.warning("transcriber.jobs_recovered", count=orphans)
        closed = await queue.db_close_hopeless(max_wait_days=MAX_WAIT_DAYS, pool=self._pool)
        if closed:
            log.warning("transcriber.hopeless_jobs_closed", count=closed)
        while job := await queue.db_claim_next(
            USD_PER_HOUR, running=list(self._running), pool=self._pool
        ):
            task = asyncio.create_task(self._run(job))
            self._running[job["id"]] = task
            task.add_done_callback(lambda _, job_id=job["id"]: self._running.pop(job_id, None))

    async def wait_running(self) -> None:
        await asyncio.gather(*self._running.values())

    async def _run(self, job: dict[str, Any]) -> None:
        try:
            await self._transcribe_or_release(job)
        except Exception:  # noqa: BLE001
            log.exception("transcriber.job_error", job_id=str(job["id"]))
            # Compté comme un essai : remis en attente sans limite, un défaut
            # du code repartirait en boucle. Si la base est tombée, ceci échoue
            # aussi et `db_requeue_orphans` reprendra le job.
            await self._retry_later(job, "erreur interne pendant la transcription")

    async def _transcribe_or_release(self, job: dict[str, Any]) -> None:
        try:
            await self._transcribe(job)
        except KeyRefusedError as exc:
            mark = keys.mark_exhausted if isinstance(exc, KeyExhaustedError) else keys.mark_invalid
            await mark(job["key_id"], pool=self._pool)
            log.warning("transcriber.key_refused", key_id=str(job["key_id"]), reason=str(exc))
            await self._release(
                job, str(exc), delay_s=0, count_attempt=False, paid_usd=exc.billed_usd
            )
        except KeyUnreadableError as exc:
            # Coffre injoignable : les vidéos n'y sont pour rien, aucune n'échoue.
            log.warning("transcriber.key_unreadable", key_id=str(job["key_id"]))
            await self._release(job, str(exc), delay_s=_UNREADABLE_KEY_DELAY_S, count_attempt=False)
        except ProviderUnavailableError as exc:
            if isinstance(exc, ProviderJobLostError):
                await launches.db_forget_provider_job(job["id"], pool=self._pool)
            await self._retry_later(job, str(exc), paid_usd=exc.billed_usd)
        except TranscriptionFailedError as exc:
            await self._fail(job, str(exc), paid_usd=exc.billed_usd)

    async def _transcribe(self, job: dict[str, Any]) -> None:
        provider = PROVIDERS[job["provider"]]
        audio = _audio_file(job["audio_path"])
        if job["provider_job_id"] is None and not await asyncio.to_thread(audio.is_file):
            raise TranscriptionFailedError("l'audio n'est plus sur le serveur")
        api_key = await get_secret_store().read_secret_by_id(
            secret_id=job["secret_id"], user_id=job["user_id"], pool=self._pool
        )
        if not api_key:
            raise KeyUnreadableError("clé de transcription illisible")

        launch_missed = False

        async def started(provider_job_id: str | None) -> None:
            nonlocal launch_missed
            if provider_job_id is not None:
                job["provider_job_id"] = provider_job_id
                await self._insist_launch(job, provider_job_id, cost_usd=None)
                return
            try:
                await db_once(
                    lambda conn, _: launches.db_record_launch(job["id"], None, conn=conn),
                    pool=self._pool,
                )
            except Exception as exc:
                if not may_pass(exc):
                    raise
                # Une erreur levée ici perdrait la réponse, déjà payée. D'ici le
                # rattrapage, la file compte ce job parmi ceux qui se lancent.
                launch_missed = True

        try:
            content = await provider.transcribe(
                audio,
                api_key=api_key,
                language=job["language"],
                provider_job_id=job["provider_job_id"],
                on_started=started,
            )
        except ProviderError as exc:
            if launch_missed:
                await self._insist_launch(job, None, cost_usd=exc.billed_usd)
            raise
        cost = provider.cost_usd(content)
        if launch_missed:
            await self._insist_launch(job, None, cost_usd=cost)
        stored = await self._store(job, content, cost)
        log.info(
            "transcriber.job_done" if stored else "transcriber.duplicate_result_dropped",
            job_id=str(job["id"]),
            duration_s=content["duration_s"],
            cost_usd=round(cost, 4),
        )
        # Seulement après l'écriture : un échec plus haut doit retrouver l'audio.
        # Gardé plus longtemps, il est supprimé par `audio_sweeper`.
        if settings.audio_done_retention_h == 0:
            await asyncio.to_thread(audio.unlink, missing_ok=True)

    async def _insist_launch(
        self, job: dict[str, Any], provider_job_id: str | None, *, cost_usd: float | None
    ) -> None:
        await db_insist(
            lambda conn, _: launches.db_record_launch(job["id"], provider_job_id, conn=conn),
            pool=self._pool,
            job_id=job["id"],
            cost_usd=cost_usd,
            provider_job_id=provider_job_id,
        )

    async def _store(self, job: dict[str, Any], content: dict[str, Any], cost: float) -> bool:
        content["metadata"]["cost_estimate_usd"] = cost
        try:
            return await db_insist(
                lambda conn, retry: outcomes.db_store_result(
                    job["id"],
                    content=content,
                    provider=job["provider"],
                    cost_usd=cost,
                    retry=retry,
                    conn=conn,
                ),
                pool=self._pool,
                job_id=job["id"],
                cost_usd=cost,
            )
        except PaidWorkLostError:
            raise
        except Exception as exc:
            # Première ligne seulement : la suite cite la ligne refusée, transcript compris.
            log.error(
                "transcriber.result_refused",
                job_id=str(job["id"]),
                error=type(exc).__name__,
                reason=str(exc).partition("\n")[0][:200],
            )
            reason = "transcript reçu, mais impossible à enregistrer"
            if job["provider_job_id"] is not None:
                # Le service garde ce texte : le relire plus tard ne coûte rien.
                raise ProviderUnavailableError(reason) from None
            # Définitif : chaque nouvel essai paierait un texte que la base refusera encore.
            failure = TranscriptionFailedError(reason)
            failure.billed_usd = cost
            raise failure from None

    async def _retry_later(
        self, job: dict[str, Any], reason: str, *, paid_usd: float = 0.0
    ) -> None:
        if job["attempts"] + 1 >= MAX_ATTEMPTS:
            await self._fail(job, reason, paid_usd=paid_usd)
            return
        delay_s = _FIRST_DELAY_S * 2 ** job["attempts"]
        log.warning(
            "transcriber.retry_later", job_id=str(job["id"]), reason=reason, delay_s=delay_s
        )
        await self._release(job, reason, delay_s=delay_s, count_attempt=True, paid_usd=paid_usd)

    async def _release(
        self,
        job: dict[str, Any],
        reason: str,
        *,
        delay_s: int,
        count_attempt: bool,
        paid_usd: float = 0.0,
    ) -> None:
        await self._close(
            job,
            lambda conn, retry: outcomes.db_release(
                job["id"],
                error=reason,
                delay_s=delay_s,
                count_attempt=count_attempt,
                paid_usd=paid_usd,
                retry=retry,
                conn=conn,
            ),
            paid_usd,
        )

    async def _fail(self, job: dict[str, Any], reason: str, *, paid_usd: float = 0.0) -> None:
        log.warning("transcriber.job_failed", job_id=str(job["id"]), reason=reason)
        await self._close(
            job,
            lambda conn, retry: outcomes.db_fail(
                job["id"], error=reason, paid_usd=paid_usd, retry=retry, conn=conn
            ),
            paid_usd,
        )

    async def _close(self, job: dict[str, Any], write: Write[None], paid_usd: float) -> None:
        if paid_usd:
            await db_insist(write, pool=self._pool, job_id=job["id"], cost_usd=paid_usd)
        else:
            # Rien de payé à perdre : `db_requeue_orphans` reprendra le job.
            await db_once(write, pool=self._pool)


def _audio_file(path: str) -> Path:
    # Le fichier est envoyé à un tiers puis supprimé : hors du volume audio, un
    # chemin inattendu ferait sortir ou disparaître autre chose.
    audio = Path(path)
    if ".." in audio.parts or not audio.is_relative_to(settings.audio_volume_dir):
        raise TranscriptionFailedError("chemin audio hors du volume")
    return audio
