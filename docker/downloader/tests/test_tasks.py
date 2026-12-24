"""Énumération et téléchargement : événements émis et fichiers laissés sur le volume."""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from downloader import tasks
from downloader.models import TaskRequest
from tests.test_models import VALID

Install = Callable[[str], Path]


def _files(folder: Path) -> list[Path]:
    return [path for path in folder.rglob("*") if path.is_file()]


async def _run(audio_dir: Path, **fields: Any) -> list[dict[str, Any]]:
    request = TaskRequest(**{**VALID, **fields})
    return [event async for event in tasks.run(request, audio_dir=audio_dir)]


@pytest.fixture
def audio_dir(tmp_path: Path) -> Path:
    path = tmp_path / "audio"
    path.mkdir()
    return path


async def test_download_leaves_only_the_audio(fake_yt_dlp: Install, audio_dir: Path) -> None:
    log = fake_yt_dlp("out('webm', b'brut'); out('mp3', b'son')")

    events = await _run(audio_dir)

    expected = audio_dir / VALID["prefix"] / "abc.mp3"
    assert events[-2] == {
        "type": "item_done",
        "item_id": "abc",
        "audio_path": str(expected),
        "metadata": {"size_bytes": 3, "format": "mp3"},
    }
    assert events[-1] == {"type": "_exit", "returncode": 0}
    assert _files(audio_dir) == [expected]
    assert expected.read_bytes() == b"son"
    # L'adresse vient après `--` : elle ne peut pas être lue comme une option.
    assert log.read_text().splitlines()[-2:] == ["--", VALID["url"]]


async def test_failed_replay_keeps_the_previous_audio(
    fake_yt_dlp: Install, audio_dir: Path
) -> None:
    final = audio_dir / VALID["prefix"] / "abc.mp3"
    final.parent.mkdir(parents=True)
    final.write_bytes(b"ancien")
    fake_yt_dlp("out('webm', b'partiel'); sys.exit('ERROR: [youtube] abc: Video unavailable')")

    events = await _run(audio_dir)

    assert events[-2] == {
        "type": "item_failed",
        "item_id": "abc",
        "error": "[youtube] abc: Video unavailable",
    }
    assert events[-1]["returncode"] == 3
    assert _files(audio_dir) == [final]
    assert final.read_bytes() == b"ancien"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (
            "sys.exit('ERROR: Postprocessing: WARNING: unable to obtain file audio codec"
            " with ffprobe')",
            "cette vidéo n'a pas de son",
        ),
        ("pass", "aucun audio obtenu (vidéo en direct ou indisponible)"),
        (
            "sys.exit('ERROR: x: Unable to extract data; please report this issue on https://y')",
            "x: Unable to extract data",
        ),
        ("sys.exit(2)", "yt-dlp a échoué (code 2)"),
    ],
)
async def test_failure_gives_a_readable_reason(
    fake_yt_dlp: Install, audio_dir: Path, body: str, reason: str
) -> None:
    fake_yt_dlp(body)

    events = await _run(audio_dir)

    assert events[-2]["error"] == reason


async def test_cookies_are_used_then_erased(
    fake_yt_dlp: Install, audio_dir: Path, tmp_path: Path
) -> None:
    copy = tmp_path / "copie"
    log = fake_yt_dlp(
        "jar = pathlib.Path(args[args.index('--cookies') + 1])\n"
        f"pathlib.Path({str(copy)!r}).write_text("
        "oct(jar.stat().st_mode & 0o777) + '\\n' + jar.read_text())\n"
        "out('mp3', b'x')"
    )
    line = ".youtube.com\tTRUE\t/\tTRUE\t0\tSID\tvaleur-secrete"

    events = await _run(audio_dir, cookies_b64=base64.b64encode(line.encode()).decode())

    mode, header, *lines = copy.read_text().splitlines()
    assert mode == "0o600"
    assert header == "# Netscape HTTP Cookie File"
    assert lines == [line]
    args = log.read_text().splitlines()
    assert not os.path.exists(args[args.index("--cookies") + 1])  # noqa: ASYNC240
    assert "valeur-secrete" not in json.dumps(events)


async def test_without_account_no_cookie_option(fake_yt_dlp: Install, audio_dir: Path) -> None:
    log = fake_yt_dlp("out('mp3', b'x')")

    await _run(audio_dir)

    assert "--cookies" not in log.read_text().splitlines()


async def test_unreadable_cookies_stop_the_task(fake_yt_dlp: Install, audio_dir: Path) -> None:
    log = fake_yt_dlp("out('mp3', b'x')")

    events = await _run(audio_dir, cookies_b64="%%%")

    assert events[-2]["error"] == "cookies illisibles"
    assert not log.exists()


async def test_tiktok_takes_the_sound_of_the_video(fake_yt_dlp: Install, audio_dir: Path) -> None:
    """La piste « audio » de TikTok est le morceau associé, pas la voix."""
    log = fake_yt_dlp("out('mp3', b'x')")

    await _run(audio_dir, platform="tiktok", url="https://www.tiktok.com/@a/video/1", item_id="1")

    args = log.read_text().splitlines()
    assert args[args.index("-f") + 1].startswith("b[acodec!=none]")


async def test_discover_lists_the_videos(fake_yt_dlp: Install, audio_dir: Path) -> None:
    flat = {"id": "a", "_type": "url", "url": "https://www.tiktok.com/@n/video/a", "duration": 12.7}
    full = {
        "id": "b",
        "url": "https://cdn.example/fichier.mp4",
        "webpage_url": "https://www.tiktok.com/@n/video/b",
        "title": "B",
        "upload_date": "20260102",
    }
    third = {"id": "c", "_type": "url", "url": "https://www.tiktok.com/@n/video/c"}
    lines = [json.dumps(flat), "pas du json", json.dumps(full), json.dumps(third)]
    fake_yt_dlp(f"print({chr(10).join(lines)!r})")

    events = await _run(
        audio_dir,
        platform="tiktok",
        command="discover",
        url="https://www.tiktok.com/@n",
        item_id=None,
        prefix=None,
    )

    discovered = events[-2]
    assert discovered["type"] == "discovered"
    assert discovered["total"] == 3
    assert [(i["id"], i["url"], i["duration_s"]) for i in discovered["items"]] == [
        ("a", "https://www.tiktok.com/@n/video/a", 12),
        ("b", "https://www.tiktok.com/@n/video/b", None),
        ("c", "https://www.tiktok.com/@n/video/c", None),
    ]
    assert discovered["items"][1]["published_at"] == "2026-01-02T00:00:00Z"
    assert events[-1] == {"type": "_exit", "returncode": 0}


async def test_discover_failure_is_reported(fake_yt_dlp: Install, audio_dir: Path) -> None:
    fake_yt_dlp("sys.exit('ERROR: introuvable')")

    events = await _run(audio_dir, command="discover")

    assert events[-2] == {"type": "error", "error": "introuvable"}
    assert events[-1]["returncode"] == 2


async def test_address_of_neither_a_video_nor_a_channel_is_explained(
    fake_yt_dlp: Install, audio_dir: Path
) -> None:
    fake_yt_dlp("sys.exit('ERROR: No suitable extractor found for URL https://x')")

    events = await _run(audio_dir, command="discover")

    assert events[-2]["error"] == "cette adresse n'est ni une vidéo ni une chaîne"


async def test_empty_discovery_is_a_failure(fake_yt_dlp: Install, audio_dir: Path) -> None:
    fake_yt_dlp("pass")

    events = await _run(audio_dir, command="discover")

    assert events[-2] == {"type": "error", "error": "aucune vidéo trouvée à cette adresse"}


async def test_silent_process_sends_heartbeats_then_is_killed(
    fake_yt_dlp: Install, audio_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "HEARTBEAT_S", 0.05)
    monkeypatch.setattr(tasks, "TIMEOUT_S", 0.4)
    fake_yt_dlp("time.sleep(60)")

    events = await _run(audio_dir)

    assert sum(e["type"] == "progress" for e in events) >= 2
    assert events[-2]["error"] == "délai dépassé"


async def test_missing_volume_is_refused(fake_yt_dlp: Install, tmp_path: Path) -> None:
    """Créer le dossier donnerait un succès, et un audio perdu avec le conteneur."""
    fake_yt_dlp("out('mp3', b'x')")

    events = await _run(tmp_path / "absent")

    assert events[-2] == {"type": "error", "error": "volume audio absent du téléchargeur"}
    assert events[-1]["returncode"] == 2
    assert not (tmp_path / "absent").exists()  # noqa: ASYNC240


async def test_link_of_a_video_in_a_playlist_lists_only_that_video(
    fake_yt_dlp: Install, audio_dir: Path
) -> None:
    log = fake_yt_dlp('print(\'{"id": "abc", "webpage_url": "https://youtu.be/abc"}\')')

    await _run(audio_dir, command="discover", url="https://www.youtube.com/watch?v=abc&list=PL1")

    assert "--no-playlist" in log.read_text().splitlines()
    # Sans elle, une chaîne YouTube arrive sans aucune date.
    assert "youtubetab:approximate_date" in log.read_text().splitlines()


async def test_download_targets_the_requested_video(fake_yt_dlp: Install, audio_dir: Path) -> None:
    log = fake_yt_dlp("out('mp3', b'x')")

    events = await _run(audio_dir)

    args = log.read_text().splitlines()
    assert f"id='{events[-2]['item_id']}'" in args[args.index("--match-filters") + 1]
    assert "--playlist-items" not in args


async def test_channel_videos_are_announced_while_the_listing_goes_on(
    fake_yt_dlp: Install, audio_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "FOUND_EVERY_S", 0.05)
    # Une description peut dépasser à elle seule la taille d'une lecture.
    long = "é" * 90_000
    first = json.dumps({"_type": "url", "id": "a", "url": "https://x/a", "description": long})
    second = json.dumps({"_type": "url", "id": "b", "url": "https://x/b"})
    fake_yt_dlp(f"print({first!r}, flush=True); time.sleep(1); print({second!r})")

    events = await _run(audio_dir, command="discover")

    found = [event for event in events if event["type"] == "found"]
    assert [item["id"] for item in found[0]["items"]] == ["a"]
    assert [item["id"] for item in events[-2]["items"]] == ["a", "b"]


@pytest.mark.parametrize(
    ("platform", "entry", "creator"),
    [
        ("youtube", {"uploader_id": "@jawed", "channel_id": "UC4", "uploader": "Jaw"}, "@jawed"),
        # Les vidéos d'une chaîne ne la nomment qu'au titre de la liste.
        ("youtube", {"uploader_id": None, "playlist_uploader_id": "@jawed"}, "@jawed"),
        # Dans une playlist, l'auteur de la vidéo n'est pas celui de la liste.
        ("youtube", {"channel_id": "UC4", "playlist_uploader_id": "@autre"}, "UC4"),
        ("tiktok", {"uploader": "tiktok", "uploader_id": "107955"}, "tiktok"),
        ("instagram", {"channel": "clea_ux", "uploader": "Cléa", "uploader_id": "9"}, "clea_ux"),
        ("youtube", {}, None),
    ],
)
async def test_search_names_the_creator(
    fake_yt_dlp: Install,
    audio_dir: Path,
    platform: str,
    entry: dict[str, Any],
    creator: str | None,
) -> None:
    fake_yt_dlp(f"print({json.dumps({'id': 'abc', **entry})!r})")
    host = {"youtube": "youtube.com/v", "tiktok": "tiktok.com/v", "instagram": "instagram.com/p/a"}

    events = await _run(
        audio_dir, platform=platform, command="discover", url=f"https://www.{host[platform]}"
    )

    assert events[-2]["items"][0]["creator"] == creator


SHEET = {"description": "Astuce 1\nAstuce 2", "timestamp": 1766577600, "uploader_id": "@jawed"}
DETAILS = {
    "caption": "Astuce 1\nAstuce 2",
    "published_at": "2025-12-24T12:00:00Z",
    "creator": "@jawed",
}


@pytest.mark.parametrize(
    ("end", "outcome"),
    [
        ("out('mp3', b'son')", "item_done"),
        ("sys.exit('ERROR: unable to obtain file audio codec with ffprobe')", "item_failed"),
    ],
)
async def test_download_gives_the_details_of_the_video(
    fake_yt_dlp: Install, audio_dir: Path, end: str, outcome: str
) -> None:
    log = fake_yt_dlp(f"out('info.json', {json.dumps(SHEET).encode()!r}); {end}")

    events = await _run(audio_dir)

    assert (events[-2]["type"], events[-2]["details"]) == (outcome, DETAILS)
    assert "--write-info-json" in log.read_text().splitlines()
    assert [path.suffix for path in _files(audio_dir)] in ([], [".mp3"])


async def test_unreadable_details_do_not_lose_the_audio(
    fake_yt_dlp: Install, audio_dir: Path
) -> None:
    fake_yt_dlp("out('info.json', b'{'); out('mp3', b'son')")

    events = await _run(audio_dir)

    assert events[-2]["type"] == "item_done"
    assert "details" not in events[-2]


async def test_search_gives_the_details_already_known(
    fake_yt_dlp: Install, audio_dir: Path
) -> None:
    fake_yt_dlp(f"print({json.dumps({'id': 'abc', **SHEET})!r})")

    events = await _run(audio_dir, command="discover")

    assert {name: events[-2]["items"][0][name] for name in DETAILS} == DETAILS


@pytest.mark.parametrize(
    ("platform", "url", "caption"),
    [
        # YouTube n'y met qu'un extrait, qui passerait pour la description entière.
        ("youtube", "https://www.youtube.com/@jawed", None),
        ("tiktok", "https://www.tiktok.com/@jawed", SHEET["description"]),
    ],
)
async def test_channel_listing_never_gives_a_shortened_caption(
    fake_yt_dlp: Install, audio_dir: Path, platform: str, url: str, caption: str | None
) -> None:
    fake_yt_dlp(f"print({json.dumps({'_type': 'url', 'id': 'abc', **SHEET})!r})")

    events = await _run(audio_dir, command="discover", platform=platform, url=url)

    assert events[-2]["items"][0]["caption"] == caption
