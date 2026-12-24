"""Transcription des audios en attente : qui paie, reprise, échecs, plafonds."""

# ruff: noqa: F811 — la fixture `pool` est importée puis reçue en paramètre.
from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
import structlog

from role_builder.db_helpers.transcription_keys import (
    reset_monthly_spend_all,
)
from role_builder.db_helpers.transcription_queue import db_claim_next
from role_builder.services.transcription import assemblyai
from role_builder.services.transcription.transcriber import MAX_ATTEMPTS, Transcriber
from tests.fake_assemblyai import KEY, FakeAssemblyAI
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.transcription_helpers import (  # noqa: F401
    USER,
    add_key,
    add_video,
    files_in,
    job_state,
    launches,
    remote,
    services,
    spend,
    work,
)


async def test_audio_becomes_a_stored_transcript(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    key_id = await add_key(pool)
    job_id = await add_video(pool, tmp_path)

    with structlog.testing.capture_logs() as logs:
        await work(pool)

    state = await job_state(pool, job_id)
    assert (state["job"], state["video"]) == ("done", "transcribed")
    content = json.loads(await pool.fetchval("SELECT content FROM transcription_results"))
    assert content["segments"] == [
        {
            "id": 0,
            "start": 0.25,
            "end": 1.5,
            "text": "Bonjour à tous.",
            "avg_logprob": None,
            "words": [{"word": "Bonjour", "start": 0.25, "end": 0.9, "probability": 0.98}],
        }
    ]
    assert (content["language"], content["duration_s"]) == ("fr", 1800)
    assert remote.uploaded == [b"son " * 10]
    assert remote.requests[0]["language_detection"] is True
    # Une demi-heure à 0,21 $ de l'heure, à la charge de la clé qui a servi.
    assert await spend(pool, key_id) == pytest.approx(0.105)
    assert state["audio_path"] not in files_in(tmp_path)
    assert KEY not in str(logs)


async def test_nothing_starts_without_a_usable_key(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    await add_key(pool, user=uuid4())  # la clé de quelqu'un d'autre
    await add_key(pool, provider="speechmatics")
    await add_key(pool, monthly_cap_usd=0.0)
    revoked = await add_key(pool)
    await pool.execute(
        "UPDATE user_transcription_keys SET status = 'invalid' WHERE id = $1", revoked
    )
    mine = await add_video(pool, tmp_path)

    await work(pool)

    assert remote.calls == []
    assert (await job_state(pool, mine))["job"] == "pending"


async def test_first_key_pays_unless_its_cap_is_reached(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    first = await add_key(pool, monthly_cap_usd=0.1)
    second = await add_key(pool)
    await add_video(pool, tmp_path)
    await work(pool)
    assert await spend(pool, first) == pytest.approx(0.105)

    await add_video(pool, tmp_path)
    await work(pool)

    assert await spend(pool, first) == pytest.approx(0.105)
    assert await spend(pool, second) == pytest.approx(0.105)


async def test_a_key_never_exceeds_its_number_of_workers(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    await add_key(pool, workers_count=2)
    jobs = [await add_video(pool, tmp_path) for _ in range(3)]

    # Sans transcrire : une transcription finie pendant la distribution libérerait un worker.
    claims = [await db_claim_next({"assemblyai": 0.21}, running=[], pool=pool) for _ in jobs]

    assert [claim["id"] if claim else None for claim in claims] == [jobs[0], jobs[1], None]


async def test_rate_limit_spaces_out_the_launches_of_a_key(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    await add_key(pool, workers_count=5, rate_limit_jobs=2, rate_limit_period_s=300)
    jobs = [await add_video(pool, tmp_path) for _ in range(5)]
    states = [["done"] * 2 + ["pending"] * 3, ["done"] * 2 + ["pending"] * 3, ["done"] * 4]

    for age, expected in zip((0, 299, 301), states, strict=True):
        await pool.execute(
            "UPDATE transcription_launches SET launched_at = now() - make_interval(secs => $1)",
            float(age),
        )
        await work(pool)
        done = [(await job_state(pool, job))["job"] for job in jobs]
        assert done[: len(expected)] == expected


async def test_rate_limit_of_a_key_does_not_slow_another_person(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    other = uuid4()
    await add_key(pool, rate_limit_jobs=1, rate_limit_period_s=300)
    await add_key(pool, user=other, workers_count=5)
    mine = [await add_video(pool, tmp_path) for _ in range(2)]
    theirs = [await add_video(pool, tmp_path, user=other) for _ in range(2)]

    await work(pool)

    states = [(await job_state(pool, job))["job"] for job in (*mine, *theirs)]
    assert states == ["done", "pending", "done", "done"]


async def test_resuming_a_paid_request_is_not_a_launch(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    key_id = await add_key(pool, rate_limit_jobs=1, rate_limit_period_s=300)
    paid = await add_video(pool, tmp_path)
    await pool.execute(
        "UPDATE transcription_jobs SET provider_job_id = 't1', transcription_key_id = $1", key_id
    )
    await pool.execute(
        "INSERT INTO transcription_launches (transcription_key_id, user_id) VALUES ($1, $2)",
        key_id,
        USER,
    )

    await work(pool)

    assert (await job_state(pool, paid))["job"] == "done"
    assert await launches(pool) == 1


@pytest.mark.parametrize("cause", ["clé illisible", "envoi impossible", "audio absent"])
async def test_video_never_submitted_does_not_use_up_the_rate(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path, cause: str
) -> None:
    await add_key(pool, rate_limit_jobs=1, rate_limit_period_s=86400)
    await add_video(pool, tmp_path)
    secret = await pool.fetchval("SELECT value_encrypted FROM user_secrets")
    if cause == "clé illisible":
        await pool.execute("UPDATE user_secrets SET value_encrypted = 'x'::bytea")
    elif cause == "envoi impossible":
        remote.forced["POST /v2/upload"] = httpx.ConnectError("coupé")
    else:
        await pool.execute("UPDATE transcription_jobs SET audio_path = audio_path || '.absent'")
    await work(pool)
    assert await launches(pool) == 0
    remote.forced.clear()
    await pool.execute("UPDATE user_secrets SET value_encrypted = $1", secret)

    following = await add_video(pool, tmp_path)
    await pool.execute("UPDATE transcription_jobs SET next_attempt_at = now() + interval '1 hour'")
    await pool.execute(
        "UPDATE transcription_jobs SET next_attempt_at = NULL WHERE id = $1", following
    )
    await work(pool)

    assert (await job_state(pool, following))["job"] == "done"


async def test_each_relaunch_counts_in_the_rate(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    await add_key(pool, rate_limit_jobs=2, rate_limit_period_s=300)
    await add_video(pool, tmp_path)
    remote.forced["GET /v2/transcript/t1"] = httpx.Response(404, json={"error": "inconnu"})
    for _ in range(4):
        await pool.execute("UPDATE transcription_jobs SET next_attempt_at = NULL")
        await work(pool)

    assert (len(remote.requests), await launches(pool)) == (2, 2)


async def test_cancelled_but_still_running_counts_for_the_key(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    key_id = await add_key(pool, workers_count=1)
    cancelled, _ = [await add_video(pool, tmp_path) for _ in range(2)]
    await pool.execute(
        "UPDATE transcription_jobs SET status = 'cancelled', transcription_key_id = $2 "
        "WHERE id = $1",
        cancelled,
        key_id,
    )

    async def claim(running: list[UUID]) -> object:
        return await db_claim_next({"assemblyai": 0.21}, running=running, pool=pool)

    assert await claim([cancelled]) is None
    assert await claim([]) is not None


@pytest.mark.parametrize("key_deleted", [False, True])
async def test_slow_but_moving_queue_is_not_given_up(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path, key_deleted: bool
) -> None:
    await add_key(pool, rate_limit_jobs=1, rate_limit_period_s=86400)
    first, second = [await add_video(pool, tmp_path) for _ in range(2)]
    await work(pool)
    await pool.execute("UPDATE transcription_jobs SET created_at = now() - interval '90 days'")
    if key_deleted:
        await pool.execute("DELETE FROM user_transcription_keys")

    await work(pool)

    assert (await job_state(pool, first))["job"] == "done"
    assert (await job_state(pool, second))["job"] == "pending"


async def test_restart_reads_the_paid_transcript_instead_of_asking_again(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    key_id = await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    await pool.execute(
        "UPDATE transcription_jobs SET status = 'claimed', provider_job_id = 't1', "
        "transcription_key_id = $1",
        key_id,
    )

    await work(pool)

    assert (await job_state(pool, job_id))["job"] == "done"
    assert not any(call.startswith("POST") for call in remote.calls)


async def test_request_already_paid_goes_back_to_its_key_even_at_its_cap(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    payer = await add_key(pool, monthly_cap_usd=0.0)
    other = await add_key(pool)
    await add_video(pool, tmp_path)
    await pool.execute(
        "UPDATE transcription_jobs SET provider_job_id = 't1', transcription_key_id = $1", payer
    )

    await work(pool)

    assert not any(call.startswith("POST") for call in remote.calls)
    assert (await spend(pool, payer), await spend(pool, other)) == (pytest.approx(0.105), 0)


async def test_running_transcriptions_count_towards_the_cap(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    await add_key(pool, workers_count=5, monthly_cap_usd=0.5)
    jobs = [await add_video(pool, tmp_path) for _ in range(4)]
    await pool.execute("UPDATE source_items SET duration_s = 7200")  # 0,42 $ chacune

    await work(pool)

    states = [(await job_state(pool, job))["job"] for job in jobs]
    assert states == ["done", "done", "pending", "pending"]


@pytest.mark.parametrize(
    ("change", "job", "reason"),
    [
        ("UPDATE acquisition_requests SET user_id = NULL", "failed", "rattaché à personne"),
        ("UPDATE acquisition_requests SET status = 'cancelled'", "cancelled", None),
        (
            "UPDATE transcription_jobs SET created_at = now() - interval '36 days'",
            "failed",
            "trop longtemps",
        ),
        ("UPDATE transcription_jobs SET created_at = now() - interval '34 days'", "pending", None),
    ],
)
async def test_job_nobody_will_pay_does_not_wait_forever(
    pool: asyncpg.Pool,
    remote: FakeAssemblyAI,
    tmp_path: Path,
    change: str,
    job: str,
    reason: str | None,
) -> None:
    job_id = await add_video(pool, tmp_path)
    await pool.execute(change)

    await work(pool)

    state = await job_state(pool, job_id)
    assert state["job"] == job
    assert (reason in state["error"]) if reason else state["error"] is None


async def test_unreadable_key_never_fails_the_video(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    await pool.execute("UPDATE user_secrets SET value_encrypted = 'x'::bytea")

    for _ in range(MAX_ATTEMPTS + 1):
        await pool.execute("UPDATE transcription_jobs SET next_attempt_at = NULL")
        await work(pool)

    state = await job_state(pool, job_id)
    assert (state["job"], state["attempts"]) == ("pending", 0)


async def test_slow_provider_keeps_the_request(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assemblyai, "_DEADLINE_S", 0.05)
    remote.polls_before_done = 10**9
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)

    await work(pool)

    state = await job_state(pool, job_id)
    assert (state["job"], state["provider_job_id"]) == ("pending", "t1")


async def test_spend_of_a_past_month_is_cleared_and_only_that(
    pool: asyncpg.Pool, remote: FakeAssemblyAI
) -> None:
    past, current = await add_key(pool), await add_key(pool)
    await pool.execute("UPDATE user_transcription_keys SET current_month_spend_usd = 5")
    await pool.execute(
        "UPDATE user_transcription_keys SET spend_month = spend_month - 40 WHERE id = $1", past
    )

    assert await reset_monthly_spend_all(pool=pool) == 1
    assert (await spend(pool, past), await spend(pool, current)) == (0, 5)


async def test_another_key_does_not_reuse_the_request_of_the_first(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    job_id = await add_video(pool, tmp_path)
    await add_key(pool)
    await pool.execute("UPDATE transcription_jobs SET provider_job_id = 'autre-compte'")

    await work(pool)

    assert (await job_state(pool, job_id))["job"] == "done"
    assert "GET /v2/transcript/autre-compte" not in remote.calls


@pytest.mark.parametrize(
    ("value", "forced", "status"),
    [
        ("mauvaise-cle", {}, "invalid"),
        (
            KEY,
            {
                "POST /v2/transcript": httpx.Response(
                    400, json={"error": "Your current account balance is negative. Please top up."}
                )
            },
            "exhausted",
        ),
    ],
)
async def test_refused_key_is_set_aside_and_the_video_waits_for_another(
    pool: asyncpg.Pool,
    remote: FakeAssemblyAI,
    tmp_path: Path,
    value: str,
    forced: dict[str, httpx.Response],
    status: str,
) -> None:
    key_id = await add_key(pool, value=value)
    job_id = await add_video(pool, tmp_path)
    remote.forced = dict(forced)

    await work(pool)

    state = await job_state(pool, job_id)
    assert (state["job"], state["video"], state["attempts"]) == (
        "pending",
        "queued_transcription",
        0,
    )
    query = "SELECT status FROM user_transcription_keys WHERE id = $1"
    assert await pool.fetchval(query, key_id) == status
    assert state["audio_path"] in files_in(tmp_path)

    remote.forced = {}
    await add_key(pool)
    await work(pool)
    assert (await job_state(pool, job_id))["job"] == "done"


@pytest.mark.parametrize(
    "outage",
    [
        httpx.Response(503),
        httpx.Response(403, json={"error": "Forbidden"}),
        httpx.Response(429, json={"error": "Too Many Requests"}),
        httpx.ConnectError("x"),
    ],
)
async def test_outage_is_retried_later_then_given_up(
    pool: asyncpg.Pool,
    remote: FakeAssemblyAI,
    tmp_path: Path,
    outage: httpx.Response | Exception,
) -> None:
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    remote.forced = {"POST /v2/upload": outage}

    await work(pool)
    state = await job_state(pool, job_id)
    assert (state["job"], state["attempts"]) == ("pending", 1)
    calls = len(remote.calls)
    await work(pool)
    assert len(remote.calls) == calls, "reprise avant l'heure"

    for _ in range(MAX_ATTEMPTS - 1):
        await pool.execute("UPDATE transcription_jobs SET next_attempt_at = now()")
        await work(pool)
    state = await job_state(pool, job_id)
    assert (state["job"], state["video"]) == ("failed", "failed")
    assert "AssemblyAI" in state["error"]


async def test_outage_after_the_request_keeps_it_for_the_next_try(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    remote.forced = {"GET /v2/transcript/t1": httpx.Response(502)}
    await work(pool)
    assert (await job_state(pool, job_id))["provider_job_id"] == "t1"

    remote.forced = {}
    await pool.execute("UPDATE transcription_jobs SET next_attempt_at = now()")
    await work(pool)

    assert (await job_state(pool, job_id))["job"] == "done"
    assert remote.calls.count("POST /v2/transcript") == 1


@pytest.mark.parametrize(
    ("error", "job", "video_error"),
    [
        (
            "language_detection cannot be performed on files with no spoken audio.",
            "failed",
            "aucune parole détectée dans cette vidéo",
        ),
        ("Transcoding failed.", "failed", "refusé par AssemblyAI : Transcoding failed."),
        ("Internal server error. Please retry your request.", "pending", None),
    ],
)
async def test_provider_error_is_final_or_asked_again(
    pool: asyncpg.Pool,
    remote: FakeAssemblyAI,
    tmp_path: Path,
    error: str,
    job: str,
    video_error: str | None,
) -> None:
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    remote.error = error

    await work(pool)

    state = await job_state(pool, job_id)
    assert (state["job"], state["error"]) == (job, video_error)
    # Une demande morte ne doit pas être reprise telle quelle au prochain essai.
    if job == "pending":
        assert state["provider_job_id"] is None


async def test_paused_meanwhile_keeps_the_text_already_paid(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_id = await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    transcriber = Transcriber(pool=pool)
    await transcriber.start_ready_jobs()
    await pool.execute("UPDATE transcription_jobs SET status = 'cancelled'")
    await transcriber.wait_running()

    assert (await job_state(pool, job_id))["job"] == "done"
    assert await pool.fetchval("SELECT count(*) FROM transcription_results") == 1
    assert await spend(pool, key_id) == pytest.approx(0.105)


async def test_unexpected_error_is_a_counted_attempt(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    remote.sentences = [{"inattendu": True}]

    await work(pool)

    state = await job_state(pool, job_id)
    assert (state["job"], state["attempts"]) == ("pending", 1)


async def test_unstorable_character_does_not_lose_a_paid_transcript(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    remote.sentences = [{"text": "a\x00b", "start": 0, "end": 1, "words": []}]

    await work(pool)

    assert (await job_state(pool, job_id))["job"] == "done"


@pytest.mark.parametrize("path", ["/etc/passwd", "{volume}/../secret", "{volume}/absent.mp3"])
async def test_file_outside_the_volume_or_missing_is_never_sent(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path, path: str
) -> None:
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    await pool.execute(
        "UPDATE transcription_jobs SET audio_path = $1", path.replace("{volume}", str(tmp_path))
    )

    await work(pool)

    assert (await job_state(pool, job_id))["job"] == "failed"
    assert remote.calls == []


def test_unknown_model_is_billed_at_the_highest_rate() -> None:
    assert assemblyai.cost_usd({"model": "universal-2", "duration_s": 3600}) == 0.15
    assert assemblyai.cost_usd({"model": "inconnu", "duration_s": 3600}) == 0.21


async def test_a_job_still_being_closed_is_not_started_twice(
    pool: asyncpg.Pool, remote: FakeAssemblyAI, tmp_path: Path
) -> None:
    """Rendu à la file par une clé refusée, il serait pris et payé par deux tâches à la fois."""
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)
    rates = {"assemblyai": 0.21}

    assert await db_claim_next(rates, running=[job_id], pool=pool) is None
    claim = await db_claim_next(rates, running=[], pool=pool)

    assert claim is not None and claim["id"] == job_id
