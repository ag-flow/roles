"""Compte Instagram entier : le vrai gallery-dl, face à un Instagram imité."""

from __future__ import annotations

import base64
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from downloader import runner, tasks
from downloader.instagram_account import account_name
from downloader.models import TaskRequest
from tests.test_models import VALID

COOKIES = base64.b64encode(
    b"# Netscape HTTP Cookie File\n.instagram.com\tTRUE\t/\tTRUE\t1999999999\tsessionid\tsecret\n"
).decode()
IMAGE = {"candidates": [{"url": "https://cdn.test/i.jpg", "width": 9, "height": 9}]}


def _media(code: str, *, video: bool, **fields: Any) -> dict[str, Any]:
    media = {"pk": "1", "id": "1", "code": code, "image_versions2": IMAGE, "caption": None}
    if video:
        clip = {"url": "https://cdn.test/v.mp4", "width": 9, "height": 9}
        media |= {"video_versions": [clip], "video_duration": 61.7}
    return media | {"taken_at": 1766577600, "user": {"username": "clea_ux"}} | fields


@pytest.fixture
def instagram(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., Path]:
    """Remplace les pages d'Instagram. Rend le fichier où les demandes sont consignées."""
    log = tmp_path / "args.txt"

    def answer(posts: list[dict[str, Any]], failure: str = "") -> Path:
        script = tmp_path / "gallery.py"
        script.write_text(
            "import json, pathlib, sys\n"
            "import gallery_dl\n"
            "from gallery_dl import exception\n"
            "from gallery_dl.extractor import instagram\n"
            f"pathlib.Path({str(log)!r}).write_text('\\n'.join(sys.argv[1:]))\n"
            "def feed(self, name):\n"
            "    assert self.extractor.cookies.get('sessionid') == 'secret'\n"
            f"    yield from json.loads({json.dumps(json.dumps(posts))})\n"
            f"    {failure or 'return'}\n"
            "instagram.InstagramAPI.user_feed = feed\n"
            "sys.exit(gallery_dl.main())\n"
        )
        monkeypatch.setattr(runner, "_gallery_dl", lambda: [sys.executable, str(script)])
        return log

    return answer


async def _discover(tmp_path: Path, **fields: Any) -> list[dict[str, Any]]:
    request = TaskRequest(
        **VALID
        | {
            "platform": "instagram",
            "command": "discover",
            "url": "https://www.instagram.com/clea_ux/reels/",
            "cookies_b64": COOKIES,
        }
        | fields
    )
    return [event async for event in tasks.run(request, audio_dir=tmp_path)]


async def test_account_gives_its_videos_and_not_its_photos(
    instagram: Callable[..., Path], tmp_path: Path
) -> None:
    caption = {"text": "Trois erreurs UX\n#design"}
    log = instagram(
        [
            _media("AAAAAAAAAAA", video=True, caption=caption),
            _media("BBBBBBBBBBB", video=False),
            _media(
                "CCCCCCCCCCC",
                video=False,
                carousel_media=[
                    _media("DDDDDDDDDDD", video=False),
                    _media("EEEEEEEEEEE", video=True),
                ],
            ),
        ]
    )

    events = await _discover(tmp_path)

    found = events[-2]
    assert (found["type"], found["total"]) == ("discovered", 2)
    assert found["items"][0] == {
        "id": "AAAAAAAAAAA",
        "url": "https://www.instagram.com/p/AAAAAAAAAAA/",
        "title": "Trois erreurs UX",
        "caption": "Trois erreurs UX\n#design",
        "duration_s": 61,
        "published_at": "2025-12-24T12:00:00Z",
        "thumbnail_url": "https://cdn.test/i.jpg",
    }
    # Vidéo d'un carrousel : son identifiant, mais l'adresse de la publication.
    second = found["items"][1]
    assert (second["id"], second["url"]) == (
        "EEEEEEEEEEE",
        "https://www.instagram.com/p/CCCCCCCCCCC/",
    )
    assert log.read_text().endswith("--\nhttps://www.instagram.com/clea_ux/posts/")
    assert events[-1] == {"type": "_exit", "returncode": 0}


async def test_video_of_a_private_account_keeps_the_id_yt_dlp_expects(
    instagram: Callable[..., Path], tmp_path: Path
) -> None:
    long_code = "AAAAAAAAAAA" + "x" * 28
    instagram([_media(long_code, video=True)])

    item = (await _discover(tmp_path))[-2]["items"][0]

    assert item["id"] == "AAAAAAAAAAA"
    assert item["url"] == f"https://www.instagram.com/p/{long_code}/"


async def test_account_without_cookies_asks_for_one(
    instagram: Callable[..., Path], tmp_path: Path
) -> None:
    log = instagram([])

    events = await _discover(tmp_path, cookies_b64=None)

    assert "ajouter un compte Instagram" in events[-2]["error"]
    assert not log.exists()


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("raise exception.AbortExtraction('HTTP redirect to login page')", "cookies"),
        ("raise exception.NotFoundError('user')", "introuvable"),
        ("raise exception.AbortExtraction('429 Too Many Requests')", "429"),
    ],
)
async def test_interrupted_listing_is_a_failure_not_a_shorter_channel(
    instagram: Callable[..., Path], tmp_path: Path, failure: str, reason: str
) -> None:
    instagram([_media("AAAAAAAAAAA", video=True)], failure)

    events = await _discover(tmp_path)

    assert events[-2]["type"] == "error"
    assert reason in events[-2]["error"]
    assert events[-1]["returncode"] == 2


async def test_videos_are_announced_while_the_listing_goes_on(
    instagram: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "FOUND_EVERY_S", 0.05)
    instagram(
        [_media("AAAAAAAAAAA", video=True), _media("BBBBBBBBBBB", video=False)],
        "__import__('time').sleep(1)",
    )

    events = await _discover(tmp_path)

    found = [event for event in events if event["type"] == "found"]
    assert [item["id"] for event in found for item in event["items"]] == ["AAAAAAAAAAA"]
    # La liste entière clôt la recherche : les annonces n'en dispensent pas.
    assert [item["id"] for item in events[-2]["items"]] == ["AAAAAAAAAAA"]


async def test_killed_listing_is_a_failure_not_a_shorter_channel(
    instagram: Callable[..., Path], tmp_path: Path
) -> None:
    """Tué, gallery-dl n'écrit aucune erreur : seul son code de sortie le dit."""
    instagram([_media("AAAAAAAAAAA", video=True)], "__import__('os')._exit(137)")

    events = await _discover(tmp_path)

    assert events[-2]["type"] == "error"
    assert events[-1]["returncode"] == 2


async def test_account_without_video_is_a_failure(
    instagram: Callable[..., Path], tmp_path: Path
) -> None:
    instagram([_media("BBBBBBBBBBB", video=False)])

    events = await _discover(tmp_path)

    assert events[-2]["error"] == "aucune vidéo trouvée à cette adresse"


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("clea_ux", "clea_ux"),
        ("clea.ux/", "clea.ux"),
        ("clea_ux/reels/?igsh=x", "clea_ux"),
        ("clea_ux/tagged/", None),
        ("reel/DhTH_gXsy5I/", None),
        ("clea_ux/reel/DhTH_gXsy5I/", None),
        ("p/DhTH_gXsy5I/", None),
        ("stories/clea_ux/1/", None),
        ("explore/", None),
        ("clea ux", None),
        ("", None),
    ],
)
def test_account_is_told_from_a_video(path: str, name: str | None) -> None:
    assert account_name(f"https://www.instagram.com/{path}") == name


def test_gallery_dl_of_the_image_replaces_a_missing_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(runner, "active", runner.YtDlp((str(tmp_path / "python"),), "1"))
    assert runner._gallery_dl()[0] == sys.executable

    (tmp_path / "gallery-dl").touch()
    assert runner._gallery_dl()[0] == str(tmp_path / "python")
