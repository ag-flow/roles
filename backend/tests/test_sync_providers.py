"""Deepgram et OpenAI : services dont la réponse contient le transcript."""

# ruff: noqa: F811 — les fixtures sont importées puis reçues en paramètre.
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
import structlog

from role_builder.db_helpers.transcription_launches import db_record_launch
from role_builder.db_helpers.transcription_queue import db_claim_next
from role_builder.services.transcription import openai_whisper
from role_builder.services.transcription.errors import ProviderUnavailableError
from tests.fake_assemblyai import KEY
from tests.services.acquisition.conftest import pool  # noqa: F401
from tests.transcription_helpers import (  # noqa: F401
    Services,
    add_key,
    add_video,
    files_in,
    job_state,
    launches,
    services,
    spend,
    work,
)

BOTH = pytest.mark.parametrize("provider", ["deepgram", "openai-whisper"])


def _fake(services: Services, provider: str) -> Any:
    return services.deepgram if provider == "deepgram" else services.openai


async def _content(pool: asyncpg.Pool) -> dict[str, Any]:
    return json.loads(await pool.fetchval("SELECT content FROM transcription_results"))


async def test_deepgram_transcript_is_stored(
    pool: asyncpg.Pool, services: Services, tmp_path: Path
) -> None:
    key_id = await add_key(pool, provider="deepgram")
    job_id = await add_video(pool, tmp_path)

    with structlog.testing.capture_logs() as logs:
        await work(pool)

    assert (await job_state(pool, job_id))["job"] == "done"
    content = await _content(pool)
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
    assert (content["provider"], content["language"], content["duration_s"]) == (
        "deepgram",
        "fr",
        1800,
    )
    assert services.deepgram.uploaded == [b"son " * 10]
    assert services.deepgram.params[0]["detect_language"] == "true"
    assert await spend(pool, key_id) == pytest.approx(0.156)
    assert files_in(tmp_path) == []
    assert KEY not in str(logs)


async def test_openai_transcript_is_stored(
    pool: asyncpg.Pool, services: Services, tmp_path: Path
) -> None:
    key_id = await add_key(pool, provider="openai-whisper")
    await add_video(pool, tmp_path)

    await work(pool)

    content = await _content(pool)
    assert [(s["id"], s["start"], s["end"], s["text"]) for s in content["segments"]] == [
        (0, 0.25, 1.5, "Bonjour à tous."),
        (1, 1.5, 2.0, "Merci."),
    ]
    assert [[w["word"] for w in s["words"]] for s in content["segments"]] == [
        ["Bonjour"],
        ["Merci"],
    ]
    assert (content["provider"], content["language"], content["duration_s"]) == (
        "openai-whisper",
        "fr",
        1800,
    )
    assert b"son son" in services.openai.bodies[0]
    assert await spend(pool, key_id) == pytest.approx(0.18)


@BOTH
async def test_known_language_is_sent(
    pool: asyncpg.Pool, services: Services, tmp_path: Path, provider: str
) -> None:
    await add_key(pool, provider=provider)
    await add_video(pool, tmp_path)
    await pool.execute("UPDATE transcription_jobs SET language = 'es'")

    await work(pool)

    if provider == "deepgram":
        assert services.deepgram.params[0]["language"] == "es"
        assert "detect_language" not in services.deepgram.params[0]
    else:
        assert b'name="language"\r\n\r\nes\r\n' in services.openai.bodies[0]


@BOTH
async def test_accepted_request_counts_in_the_rate(
    pool: asyncpg.Pool, services: Services, tmp_path: Path, provider: str
) -> None:
    await add_key(
        pool, provider=provider, workers_count=5, rate_limit_jobs=1, rate_limit_period_s=300
    )
    jobs = [await add_video(pool, tmp_path) for _ in range(2)]

    await work(pool)
    await work(pool)

    assert [(await job_state(pool, job))["job"] for job in jobs] == ["done", "pending"]
    assert await launches(pool) == 1


@BOTH
async def test_wrong_key_is_set_aside_and_the_next_service_takes_over(
    pool: asyncpg.Pool, services: Services, tmp_path: Path, provider: str
) -> None:
    wrong = await add_key(pool, provider=provider, value="mauvaise-cle")
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)

    await work(pool)
    await work(pool)

    status = await pool.fetchval("SELECT status FROM user_transcription_keys WHERE id = $1", wrong)
    assert (status, (await job_state(pool, job_id))["job"]) == ("invalid", "done")


@pytest.mark.parametrize(
    ("provider", "forced", "key", "job"),
    [
        ("deepgram", httpx.Response(402, json={"err_msg": "no funds"}), "exhausted", "pending"),
        ("deepgram", httpx.Response(429, json={}), "active", "pending"),
        ("deepgram", httpx.Response(504, text="<html>"), "active", "pending"),
        ("deepgram", httpx.Response(400, json={"err_msg": "corrupt data"}), "active", "failed"),
        ("deepgram", httpx.ReadTimeout("long"), "active", "pending"),
        (
            "openai-whisper",
            httpx.Response(429, json={"error": {"code": "insufficient_quota"}}),
            "exhausted",
            "pending",
        ),
        (
            "openai-whisper",
            httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}}),
            "active",
            "pending",
        ),
        ("openai-whisper", httpx.Response(500, text="<html>"), "active", "pending"),
        # Modèle retiré par OpenAI : les vidéos n'y sont pour rien.
        (
            "openai-whisper",
            httpx.Response(404, json={"error": {"code": "model_not_found"}}),
            "invalid",
            "pending",
        ),
        (
            "openai-whisper",
            httpx.Response(400, json={"error": {"message": "Invalid file format."}}),
            "active",
            "failed",
        ),
        ("openai-whisper", httpx.ConnectError("coupé"), "active", "pending"),
    ],
)
async def test_each_refusal_blames_the_right_culprit(
    pool: asyncpg.Pool,
    services: Services,
    tmp_path: Path,
    provider: str,
    forced: httpx.Response | Exception,
    key: str,
    job: str,
) -> None:
    key_id = await add_key(pool, provider=provider)
    job_id = await add_video(pool, tmp_path)
    _fake(services, provider).forced = forced

    await work(pool)

    status = await pool.fetchval("SELECT status FROM user_transcription_keys WHERE id = $1", key_id)
    assert (status, (await job_state(pool, job_id))["job"]) == (key, job)
    assert await launches(pool) == 0


@BOTH
async def test_video_without_speech_fails_with_a_readable_reason(
    pool: asyncpg.Pool, services: Services, tmp_path: Path, provider: str
) -> None:
    services.deepgram.utterances = []
    services.openai.text = " "
    key_id = await add_key(pool, provider=provider)
    job_id = await add_video(pool, tmp_path)

    await work(pool)

    state = await job_state(pool, job_id)
    assert (state["job"], state["error"]) == ("failed", "aucune parole détectée dans cette vidéo")
    # Facturée quand même : le plafond mensuel doit la voir.
    assert await spend(pool, key_id) == pytest.approx(0.156 if provider == "deepgram" else 0.18)


@pytest.fixture
def two_pieces(monkeypatch: pytest.MonkeyPatch) -> None:
    async def split(audio: Path, folder: Path) -> list[Path]:
        pieces = [folder / "0.mp3", folder / "1.mp3"]
        for index, piece in enumerate(pieces):
            piece.write_bytes(b"morceau %d" % index)
        return pieces

    monkeypatch.setattr(openai_whisper, "MAX_BYTES", 39)
    monkeypatch.setattr(openai_whisper, "_split", split)
    monkeypatch.setattr(openai_whisper, "RETRY_DELAYS_S", (0.0, 0.0))


async def test_audio_too_big_for_openai_is_sent_in_pieces(
    pool: asyncpg.Pool, services: Services, tmp_path: Path, two_pieces: None
) -> None:
    key_id = await add_key(pool, provider="openai-whisper")
    await add_video(pool, tmp_path)

    await work(pool)

    content = await _content(pool)
    assert [b"morceau %d" % i in body for i, body in enumerate(services.openai.bodies)] == [
        True
    ] * 2
    assert [(s["id"], s["start"]) for s in content["segments"]] == [
        (0, 0.25),
        (1, 1.5),
        (2, 1800.25),
        (3, 1801.5),
    ]
    assert content["segments"][2]["words"][0]["start"] == 1800.25
    assert content["duration_s"] == 3600
    assert (await spend(pool, key_id), await launches(pool)) == (pytest.approx(0.36), 1)


@pytest.mark.parametrize(("refusals", "job", "cost"), [(2, "done", 0.36), (3, "pending", 0.18)])
async def test_paid_pieces_are_not_paid_again_for_a_passing_failure(
    pool: asyncpg.Pool,
    services: Services,
    tmp_path: Path,
    two_pieces: None,
    monkeypatch: pytest.MonkeyPatch,
    refusals: int,
    job: str,
    cost: float,
) -> None:
    left = [refusals]
    ask = openai_whisper._ask

    async def flaky(client: httpx.AsyncClient, audio: Path, language: str | None) -> dict[str, Any]:
        if audio.name == "1.mp3" and left[0] > 0:
            left[0] -= 1
            raise ProviderUnavailableError("OpenAI indisponible (HTTP 500)")
        return await ask(client, audio, language)

    monkeypatch.setattr(openai_whisper, "_ask", flaky)
    key_id = await add_key(pool, provider="openai-whisper")
    job_id = await add_video(pool, tmp_path)

    await work(pool)

    assert (await job_state(pool, job_id))["job"] == job
    assert await spend(pool, key_id) == pytest.approx(cost)


def test_tiny_last_piece_is_dropped(tmp_path: Path) -> None:
    (tmp_path / "000.mp3").write_bytes(b"x" * 5000)
    (tmp_path / "001.mp3").write_bytes(b"x" * 300)

    assert [path.name for path in openai_whisper._pieces(tmp_path)] == ["000.mp3"]


@BOTH
async def test_service_down_hands_the_video_to_the_next(
    pool: asyncpg.Pool, services: Services, tmp_path: Path, provider: str
) -> None:
    _fake(services, provider).forced = httpx.Response(503, text="<html>")
    await add_key(pool, provider=provider)
    await add_key(pool)
    job_id = await add_video(pool, tmp_path)

    await work(pool)
    await pool.execute("UPDATE transcription_jobs SET next_attempt_at = NULL")
    await work(pool)

    assert (await job_state(pool, job_id))["job"] == "done"
    assert (await _content(pool))["provider"] == "assemblyai"


async def test_rate_counts_from_the_start_and_only_once(
    pool: asyncpg.Pool, services: Services, tmp_path: Path
) -> None:
    await add_key(
        pool,
        provider="openai-whisper",
        workers_count=3,
        rate_limit_jobs=2,
        rate_limit_period_s=300,
    )
    for _ in range(3):
        await add_video(pool, tmp_path)

    async def claim() -> dict[str, Any] | None:
        return await db_claim_next({"openai-whisper": 0.36}, running=[], pool=pool)

    first = await claim()
    assert first is not None
    await pool.execute(
        "UPDATE transcription_jobs SET claimed_at = claimed_at - interval '4 minutes'"
    )
    async with pool.acquire() as conn:
        await db_record_launch(first["id"], None, conn=conn)

    assert await claim() is not None
    assert await claim() is None
    await pool.execute(
        "UPDATE transcription_launches SET launched_at = launched_at - interval '61 seconds'"
    )
    await pool.execute("UPDATE transcription_jobs SET status = 'done' WHERE id = $1", first["id"])
    assert await claim() is not None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent de cette machine")
async def test_split_cuts_a_real_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    audio = tmp_path / "audio.mp3"
    make = ["-f", "lavfi", "-i", "sine=duration=5", "-ac", "1", "-b:a", "32k", str(audio)]
    process = await asyncio.create_subprocess_exec("ffmpeg", "-loglevel", "error", *make)
    assert await process.wait() == 0
    monkeypatch.setattr(openai_whisper, "PIECE_S", 2)
    folder = tmp_path / "morceaux"
    folder.mkdir()

    pieces = await openai_whisper._split(audio, folder)

    assert len(pieces) == 3
    assert all(piece.stat().st_size > 1000 for piece in pieces)
