"""Rappelle les clients dont le travail est terminé.

Tout l'état est en base (`job_callbacks`) : après un arrêt, la boucle reprend où elle en était.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import structlog

from role_builder.db_helpers import job_callbacks as callbacks
from role_builder.services.callbacks.target import TIMEOUT_S, CallbackError, call, unseal
from role_builder.services.jobs import is_over
from role_builder.services.twins import settle_twins

log = structlog.get_logger(__name__)

IDLE_S = 5.0
# Un premier appel, puis 9 essais après 1, 2, 4… 256 minutes : 8 h 31 en tout.
MAX_ATTEMPTS = 10
_FIRST_DELAY = timedelta(minutes=1)
# Bien plus long que l'appel : repris trop tôt, il serait fait deux fois.
_LEASE = timedelta(seconds=6 * TIMEOUT_S)
_BATCH = 20


def delay_after(attempt: int) -> timedelta | None:
    """Attente après l'échec de l'essai `attempt` (1 pour le premier) ; None : abandon."""
    if attempt >= MAX_ATTEMPTS:
        return None
    return _FIRST_DELAY * 2 ** (attempt - 1)


class CallbackNotifier:
    def __init__(self, *, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def run_loop(self, stop: asyncio.Event) -> None:
        log.info("callbacks.loop_start")
        while not stop.is_set():
            try:
                await self.run_once()
            except Exception:  # noqa: BLE001 — la boucle survit à une base absente
                log.exception("callbacks.loop_error")
            try:
                await asyncio.wait_for(stop.wait(), timeout=IDLE_S)
            except TimeoutError:
                continue
        log.info("callbacks.loop_stop")

    async def run_once(self) -> None:
        await self._follow_jobs()
        await self._call_clients()

    async def _follow_jobs(self) -> None:
        rows = await self._open()
        if any(_just_finished(row) for row in rows):
            # Une vidéo en échec peut être remplacée par sa jumelle d'un autre réseau, ce qui
            # rouvre le travail : le régler d'abord, sinon le client serait prévenu trop tôt.
            try:
                await settle_twins(pool=self._pool)
            except Exception:  # noqa: BLE001 — un défaut des doublons ne prive personne de son rappel
                log.exception("callbacks.twins_error")
            rows = await self._open()
        await self._reopen(rows)
        finished = [row["job_id"] for row in rows if _just_finished(row)]
        if finished:
            await callbacks.db_mark_finished(finished, pool=self._pool)
            log.info("callbacks.jobs_finished", job_ids=[str(job_id) for job_id in finished])

    async def _open(self) -> list[dict[str, Any]]:
        return await callbacks.db_list_open_callbacks(pool=self._pool)

    async def _reopen(self, rows: list[dict[str, Any]]) -> None:
        reopened = [
            row["job_id"] for row in rows if row["callback_status"] == "pending" and not is_over(row)
        ]
        if reopened:
            await callbacks.db_mark_reopened(reopened, pool=self._pool)
            log.info("callbacks.jobs_reopened", job_ids=[str(job_id) for job_id in reopened])

    async def _call_clients(self) -> None:
        closed = await callbacks.db_abandon_interrupted(
            max_attempts=MAX_ATTEMPTS, error="dernier essai interrompu", pool=self._pool
        )
        if closed:
            log.warning("callbacks.interrupted_abandoned", count=closed)
        due = await callbacks.db_claim_due(
            max_attempts=MAX_ATTEMPTS, lease=_LEASE, limit=_BATCH, pool=self._pool
        )
        # Ensemble : un client lent ne retarde pas les autres.
        results = await asyncio.gather(*(self._call(row) for row in due), return_exceptions=True)
        for row, result in zip(due, results, strict=True):
            if isinstance(result, BaseException):
                # Rien à défaire : l'essai sera repris à la fin de son délai (`_LEASE`).
                log.error(
                    "callbacks.call_error", job_id=str(row["job_id"]), kind=type(result).__name__
                )

    async def _call(self, row: dict[str, Any]) -> None:
        job_id, attempt = row["job_id"], row["attempts"]
        try:
            await call(unseal(row["target_encrypted"]), job_id=job_id, now=datetime.now(UTC))
        except CallbackError as exc:
            retry_in = delay_after(attempt)
            await callbacks.db_mark_failed(
                job_id, attempt=attempt, error=str(exc), retry_in=retry_in, pool=self._pool
            )
            log.warning(
                "callbacks.abandoned" if retry_in is None else "callbacks.refused",
                job_id=str(job_id),
                attempt=attempt,
                reason=str(exc),
            )
            return
        await callbacks.db_mark_sent(job_id, attempt=attempt, pool=self._pool)
        log.info("callbacks.sent", job_id=str(job_id), attempt=attempt)


def _just_finished(row: dict[str, Any]) -> bool:
    # `in_flight` : l'échec d'une vidéo n'est pas fini d'écrire, ses doublons ne peuvent
    # pas encore prendre sa place.
    return row["callback_status"] == "waiting" and not row["in_flight"] and is_over(row)
