"""Orchestrateur des téléchargements.

Prend les `scraping_jobs` en attente dans l'ordre d'arrivée (FOR UPDATE SKIP
LOCKED), les confie au téléchargeur (`downloader_client.run_task`) et transmet
ses événements à `event_handlers.handle_scraper_event`.

Simultanéité : `settings.max_concurrent_scrapers`.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any

import asyncpg
import structlog

from role_builder.config import settings
from role_builder.db_helpers import acquisition_requests as ar
from role_builder.db_helpers import scraping_jobs as sj
from role_builder.db_helpers import source_items
from role_builder.db_helpers import sources as sm
from role_builder.db_helpers.account_calls import db_record_outcome
from role_builder.db_helpers.job_resume import db_lift_finished_pause
from role_builder.services.account_blame import is_account_to_blame
from role_builder.services.audio_sweeper import check_disk_guard
from role_builder.services.download_request import RequestError, build_request
from role_builder.services.downloader_client import (
    DownloaderError,
    DownloaderUnreachableError,
    DownloadInterruptedError,
    run_task,
)
from role_builder.services.event_handlers import SearchCancelledError, handle_scraper_event
from role_builder.services.twins import settle_twins

log = structlog.get_logger(__name__)

# Arrêt de la file après une panne : le temps d'un redémarrage, sans user en un
# instant les essais de toutes les vidéos en attente.
OUTAGE_PAUSE_S = 15.0
_QUEUE_POLL_S = 2.0
# Au-delà, la vidéo est elle-même suspecte de faire tomber le téléchargeur.
_MAX_INTERRUPTIONS = 3


class ScraperOrchestrator:
    """One instance per backend process. Use `run_loop` for the long-lived task."""

    def __init__(self, *, pool: asyncpg.Pool, worker_id: str = "orchestrator-1") -> None:
        self._pool = pool
        self._worker_id = worker_id
        self._semaphore = asyncio.Semaphore(settings.max_concurrent_scrapers)
        self._resume_at = 0.0
        self._disk_refusal: str | None = None

    async def process_one_job(self, job: dict[str, Any]) -> None:
        """Run a single scraping job: build payload, stream events, mark lifecycle."""
        job_id = job["id"]
        source_id = job["source_id"]

        await sj.mark_job_processing(job_id, pool=self._pool)

        source = await sm.get_source(source_id, pool=self._pool)
        if source is None:
            await self._fail_job(
                job,
                job_id,
                f"source {source_id} not found",
                "orchestrator.source_missing",
                source_id=str(source_id),
            )
            return

        log.info(
            "orchestrator.process_start",
            job_id=str(job_id),
            platform=source["platform"],
            command=job["command"],
        )

        returncode: int | None = None
        reason: str | None = None
        try:
            request = await build_request(job, source, pool=self._pool)
            # Fermé dès la sortie : c'est ce départ qui arrête la tâche distante.
            async with contextlib.aclosing(run_task(request)) as events:
                async for event in events:
                    if event["type"] == "_exit":
                        returncode = event["returncode"]
                        continue
                    if event["type"] in ("error", "item_failed"):
                        reason = event["error"]
                    await handle_scraper_event(event, job, pool=self._pool)
        except SearchCancelledError:
            log.info("orchestrator.search_cancelled", job_id=str(job_id))
            # Travail arrêté : le job y passe `cancelled`, et non en attente.
            await sj.requeue_job(job_id, attempted=True, pool=self._pool)
            return
        except (DownloaderUnreachableError, DownloadInterruptedError) as exc:
            await self._postpone_job(job, exc)
            return
        except (DownloaderError, RequestError) as exc:
            await self._fail_job(job, job_id, str(exc), "orchestrator.download_error")
            return
        except Exception as exc:  # noqa: BLE001 — orchestrator must keep running
            await self._fail_job(
                job,
                job_id,
                f"orchestrator error: {exc}",
                "orchestrator.process_error",
                exc_info=True,
            )
            return

        if job["credentials_id"] is not None:
            failed = returncode != 0 and is_account_to_blame(reason)
            await db_record_outcome(job_id, failed=failed, pool=self._pool)
        if returncode == 0:
            await sj.mark_job_done(job_id, pool=self._pool)
        else:
            await self._fail_job(
                job,
                job_id,
                reason or f"downloader ended with returncode {returncode}",
                "orchestrator.returncode_nonzero",
            )

    async def run_loop(self, stop_event: asyncio.Event) -> None:
        """Long-lived worker loop. Pulls pending jobs and dispatches them.

        Jusqu'à `max_concurrent_scrapers` jobs tournent réellement en
        parallèle : le sémaphore est acquis *avant* le claim (pour ne jamais
        claimer plus que la capacité), et chaque job est traité dans sa
        propre task. Un job long ne bloque plus les autres tenants/requêtes.
        """
        log.info("orchestrator.loop_start", worker_id=self._worker_id)
        try:
            requeued = await sj.requeue_stale_jobs(pool=self._pool)
            if requeued:
                log.warning("orchestrator.recovered_stale_jobs", count=requeued)
        except Exception:  # noqa: BLE001 — la reprise ne doit pas empêcher le démarrage
            log.exception("orchestrator.recover_error")
        in_flight: set[asyncio.Task[None]] = set()
        while not stop_event.is_set():
            await self._semaphore.acquire()
            if stop_event.is_set():
                self._semaphore.release()
                break
            if pause := await self._pause_needed():
                self._semaphore.release()
                await _wait(stop_event, pause)
                continue
            try:
                await self._settle_twins()
                job = await sj.claim_next_pending_job(self._worker_id, pool=self._pool)
            except Exception:  # noqa: BLE001 — la boucle doit survivre à une erreur DB
                log.exception("orchestrator.claim_error", worker_id=self._worker_id)
                self._semaphore.release()
                job = None
            if job is None:
                self._semaphore.release()
                await _wait(stop_event, _QUEUE_POLL_S)
                continue
            task = asyncio.create_task(self._process_and_release(job))
            in_flight.add(task)
            task.add_done_callback(in_flight.discard)
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)
        log.info("orchestrator.loop_stop", worker_id=self._worker_id)

    async def _process_and_release(self, job: dict[str, Any]) -> None:
        """Traite un job puis libère le sémaphore, quoi qu'il arrive.

        Toute exception est loguée ici (pas propagée) : une erreur DB
        transitoire sur un job ne doit tuer ni la task ni la boucle (BUG-09).
        """
        try:
            await self.process_one_job(job)
        except Exception:  # noqa: BLE001 — la boucle doit survivre
            log.exception("orchestrator.job_error", job_id=str(job.get("id")))
        finally:
            self._semaphore.release()

    # --- internals -------------------------------------------------------

    async def _settle_twins(self) -> None:
        """Écarte les doublons, sans jamais arrêter la file : au pire, l'un d'eux est repayé."""
        try:
            await settle_twins(pool=self._pool)
        except Exception:  # noqa: BLE001 — les téléchargements comptent plus que les doublons
            log.exception("orchestrator.twins_error")

    async def _pause_needed(self) -> float:
        """Secondes à attendre avant de prendre une vidéo : panne récente ou disque inutilisable.

        Vérifié avant de prendre une vidéo : prise puis refusée, elle échouerait
        pour une cause qui n'est pas la sienne.
        """
        guard = await check_disk_guard()
        refusal = guard[2] if guard else None
        # Une ligne par changement : la garde est relue à chaque passage.
        if refusal != self._disk_refusal:
            if guard is not None:
                reason, log_fields, event_name = guard
                log.error(event_name, reason=reason, **log_fields)
            else:
                log.info("orchestrator.disk_available")
            self._disk_refusal = refusal
        if guard is not None:
            return OUTAGE_PAUSE_S
        # En dernier : une panne survenue pendant la lecture du disque compte aussi.
        return max(0.0, self._resume_at - time.monotonic())

    async def _postpone_job(self, job: dict[str, Any], exc: DownloaderError) -> None:
        """Remet la tâche en attente après une panne du téléchargeur."""
        self._resume_at = time.monotonic() + OUTAGE_PAUSE_S
        attempted = isinstance(exc, DownloadInterruptedError)
        # `attempts` a été lu avant que la prise du job ne le relève.
        if attempted and job["attempts"] + 1 >= _MAX_INTERRUPTIONS:
            await self._fail_job(job, job["id"], str(exc), "orchestrator.download_error")
            return
        log.warning("orchestrator.postponed", job_id=str(job["id"]), reason=str(exc))
        await sj.requeue_job(job["id"], attempted=attempted, pool=self._pool)

    async def _fail_job(
        self,
        job: dict[str, Any],
        job_id: Any,
        err: str,
        event: str,
        *,
        exc_info: bool = False,
        **log_fields: Any,
    ) -> None:
        """Factorise log + mark_job_failed + propagation, répétés à chaque
        sortie en échec de `process_one_job`. L'appelant garde le `return`.
        `exc_info=True` (le seul site avec une exception inattendue) bascule
        sur `log.exception` pour capturer la trace ; les autres refus sont
        des décisions attendues (`log.error` suffit).
        """
        if exc_info:
            log.exception(event, job_id=str(job_id), **log_fields)
        else:
            log.error(event, job_id=str(job_id), reason=err, **log_fields)
        await sj.mark_job_failed(job_id, err, pool=self._pool)
        await self._propagate_discover_failure(job, err)
        await self._propagate_download_failure(job, err)

    async def _propagate_discover_failure(self, job: dict[str, Any], reason: str) -> None:
        """Un job `discover` échoué doit sortir la requête de `discovering`.

        Sinon `request_status` répond `discovering` à jamais (le ticket
        asynchrone devient un trou noir). Sans effet pour les jobs `download`
        (cf. `_propagate_download_failure`) ni pour les sources V1 sans requête.
        """
        if job.get("command") != "discover":
            return
        source_id = job["source_id"]
        try:
            await sm.update_source_status(source_id, "discovery_failed", pool=self._pool)
            request = await ar.get_by_source_id(source_id, pool=self._pool)
            if request is not None and request["status"] in ("discovering", "discovered"):
                await ar.update_status(request["request_key"], "failed", pool=self._pool)
                log.warning(
                    "orchestrator.discovery_failed",
                    request_key=request["request_key"],
                    reason=reason,
                )
        except Exception:  # noqa: BLE001 — best-effort, ne doit pas masquer l'échec initial
            log.exception("orchestrator.propagate_failure_error", source_id=str(source_id))

    async def _propagate_download_failure(self, job: dict[str, Any], reason: str) -> None:
        """Une vidéo dont le job échoue passe `failed`, seul état relançable.

        Laissée `pending_download` sans job en vol, elle ferait attendre la
        requête à jamais, invisible pour `retry_failed`.
        """
        item_id = job.get("source_item_id")
        if job.get("command") != "download" or item_id is None:
            return
        try:
            item = await source_items.get_by_id(item_id, pool=self._pool)
            if item is not None:
                await source_items.update_source_item_status(
                    job["source_id"],
                    item["platform_item_id"],
                    "failed",
                    error=reason,
                    pool=self._pool,
                )
                await db_lift_finished_pause(item_id, pool=self._pool)
        except Exception:  # noqa: BLE001 — best-effort, ne doit pas masquer l'échec initial
            log.exception("orchestrator.propagate_failure_error", source_item_id=str(item_id))


async def _wait(stop_event: asyncio.Event, seconds: float) -> None:
    """Attend, en s'interrompant à l'arrêt du service."""
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)
