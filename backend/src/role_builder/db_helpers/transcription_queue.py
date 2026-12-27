"""File des transcriptions : prise et reprise des `transcription_jobs`.

Chaque changement d'état du job et de sa vidéo tient dans une seule transaction.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg

from role_builder.db_helpers.transcription_outcomes import db_set_item_status

# Les clés servent dans l'ordre choisi par la personne : la suivante ne prend le
# job que si les précédentes sont complètes (workers, rythme, plafond), refusées
# ou épuisées. Si aucune ne peut le prendre, le job attend.
# Exception : une demande déjà faite attend la clé qui l'a payée, même au plafond :
# une autre la paierait une seconde fois.
# Le plafond compte aussi les transcriptions en cours : il est dépassé d'une vidéo au plus.
# Les totaux par clé sont calculés une fois : au rythme atteint, toute la file est relue.
_CLAIM = """
    WITH rate AS (
        SELECT * FROM unnest($1::text[], $2::float8[]) AS r(provider, usd)
    ), running AS MATERIALIZED (
        SELECT j.transcription_key_id AS key_id, count(*) AS jobs,
               -- Pas encore comptées dans `launched`.
               count(*) FILTER (WHERE j.provider_job_id IS NULL AND NOT EXISTS (
                   SELECT 1 FROM transcription_launches l
                   WHERE l.transcription_key_id = j.transcription_key_id
                     AND l.launched_at = j.claimed_at)) AS launching,
               sum(COALESCE(i.duration_s, 3600) / 3600.0 * rate.usd) AS usd
        FROM transcription_jobs j JOIN source_items i ON i.id = j.source_item_id
        JOIN user_transcription_keys uk ON uk.id = j.transcription_key_id
        LEFT JOIN rate ON rate.provider = uk.provider
        -- Annulée en cours de route, une transcription continue et sera facturée.
        WHERE j.status = 'claimed' OR (j.status = 'cancelled' AND j.id = ANY($3::uuid[]))
        GROUP BY 1
    ), launched AS MATERIALIZED (
        SELECT uk.id AS key_id, count(*) AS jobs
        FROM user_transcription_keys uk
        JOIN transcription_launches l ON l.transcription_key_id = uk.id
         AND l.launched_at > now() - make_interval(secs => uk.rate_limit_period_s)
        GROUP BY 1
    )
    SELECT j.id, j.source_item_id, j.audio_path, j.language, j.attempts,
           CASE WHEN j.transcription_key_id = k.id THEN j.provider_job_id END AS provider_job_id,
           k.id AS key_id, k.user_id, k.secret_id, k.provider
    FROM transcription_jobs j
    JOIN source_items i ON i.id = j.source_item_id
    JOIN acquisition_requests r ON r.source_id = i.source_id
    CROSS JOIN LATERAL (
        SELECT uk.id, uk.user_id, uk.secret_id, uk.provider
        FROM user_transcription_keys uk
        LEFT JOIN running ON running.key_id = uk.id
        LEFT JOIN launched ON launched.key_id = uk.id
        CROSS JOIN LATERAL (
            SELECT j.provider_job_id IS NOT NULL AND j.transcription_key_id = uk.id AS paid
        ) already
        WHERE uk.user_id = r.user_id AND uk.status = 'active' AND uk.secret_id IS NOT NULL
          AND uk.provider = ANY($1::text[])
          AND COALESCE(running.jobs, 0) < uk.workers_count
          AND (already.paid IS TRUE OR (
              (uk.monthly_cap_usd IS NULL
               OR uk.current_month_spend_usd + COALESCE(running.usd, 0) < uk.monthly_cap_usd)
              AND (uk.rate_limit_jobs IS NULL
                   OR COALESCE(running.launching, 0) + COALESCE(launched.jobs, 0)
                      < uk.rate_limit_jobs)
              AND NOT EXISTS (
                  SELECT 1 FROM user_transcription_keys payer
                  WHERE j.provider_job_id IS NOT NULL AND payer.id = j.transcription_key_id
                    AND payer.status = 'active' AND payer.secret_id IS NOT NULL
                    AND payer.provider = ANY($1::text[]))))
        -- La clé qui vient d'échouer passe la dernière : son service est peut-être en panne.
        ORDER BY (j.error IS NOT NULL AND already.paid IS NOT TRUE
                  AND uk.id = j.transcription_key_id) IS TRUE, uk.priority, uk.created_at
        LIMIT 1
    ) k
    WHERE j.status = 'pending'
      -- Rendu à la file, mais sa tâche se termine encore : repris là, il serait payé deux fois.
      AND j.id <> ALL($3::uuid[])
      AND r.status <> 'cancelled'
      AND (j.next_attempt_at IS NULL OR j.next_attempt_at <= now())
    ORDER BY j.priority DESC, j.created_at
    LIMIT 1
    FOR UPDATE OF j SKIP LOCKED
"""


async def db_claim_next(
    usd_per_hour: dict[str, float], *, running: list[UUID], pool: asyncpg.Pool
) -> dict[str, Any] | None:
    """Prend la plus ancienne transcription faisable, avec la clé qui la paiera.

    `usd_per_hour` : services utilisables et leur tarif, pour estimer celles en cours.
    `running` : jobs dont la transcription tourne encore, annulés compris.
    """
    async with pool.acquire() as conn, conn.transaction():
        row = await conn.fetchrow(_CLAIM, list(usd_per_hour), list(usd_per_hour.values()), running)
        if row is None:
            return None
        await conn.execute(
            "UPDATE transcription_jobs SET status = 'claimed', claimed_at = now(), "
            "transcription_key_id = $2, provider_job_id = $3, updated_at = now() WHERE id = $1",
            row["id"],
            row["key_id"],
            row["provider_job_id"],
        )
        await db_set_item_status(conn, row["source_item_id"], "transcribing")
    return dict(row)


async def db_requeue_orphans(running: list[UUID], *, pool: asyncpg.Pool) -> int:
    """Remet en attente les jobs pris dont personne ne s'occupe plus.

    Suppose un seul backend.
    """
    rows = await pool.fetch(
        """
        WITH freed AS (
            UPDATE transcription_jobs SET status = 'pending', updated_at = now()
            WHERE status = 'claimed' AND NOT (id = ANY($1::uuid[]))
            RETURNING source_item_id
        )
        UPDATE source_items SET status = 'queued_transcription', updated_at = now()
        WHERE id IN (SELECT source_item_id FROM freed)
        RETURNING id
        """,
        running,
    )
    return len(rows)


async def db_close_hopeless(*, max_wait_days: int, pool: asyncpg.Pool) -> int:
    """Clôt les jobs en attente qu'aucune clé ne viendra payer.

    Leur audio n'est jamais balayé tant qu'ils attendent : il finirait par remplir le
    disque. Une file lente mais qui avance (rythme limité) n'est pas sans espoir.
    """
    rows = await pool.fetch(
        """
        WITH hopeless AS (
            SELECT j.id, CASE
                WHEN r.status = 'cancelled' THEN 'CANCELLED'
                WHEN r.user_id IS NULL THEN
                    'aucune clé de transcription : ce travail n''est rattaché à personne'
                ELSE 'aucune clé de transcription utilisable depuis trop longtemps'
            END AS reason
            FROM transcription_jobs j
            JOIN source_items i ON i.id = j.source_item_id
            LEFT JOIN acquisition_requests r ON r.source_id = i.source_id
            WHERE j.status = 'pending'
              AND (r.user_id IS NULL OR r.status = 'cancelled'
                   OR (j.created_at < now() - make_interval(days => $1)
                       AND NOT EXISTS (
                           SELECT 1 FROM transcription_launches l
                           WHERE l.user_id = r.user_id
                             AND l.launched_at > now() - make_interval(days => $1))))
        ), closed AS (
            UPDATE transcription_jobs j
            SET status = CASE h.reason WHEN 'CANCELLED' THEN 'cancelled' ELSE 'failed' END,
                error = h.reason, completed_at = now(), updated_at = now()
            FROM hopeless h WHERE j.id = h.id AND j.status = 'pending'
            RETURNING j.source_item_id, h.reason
        )
        UPDATE source_items i SET status = 'failed', error = c.reason, updated_at = now()
        -- En pause, la vidéo garde son état : la reprise repart de là.
        FROM closed c WHERE i.id = c.source_item_id AND c.reason <> 'CANCELLED'
        RETURNING i.id
        """,
        max_wait_days,
    )
    return len(rows)
