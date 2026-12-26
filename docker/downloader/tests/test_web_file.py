"""Fichier vidéo désigné par son lien : de l'adresse au mp3, avec le vrai ffmpeg."""

from __future__ import annotations

import asyncio
import http.server
import json
import os
import shutil
import struct
import subprocess
import sys
import threading
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from downloader import tasks, web_file
from downloader.app import app
from downloader.models import TaskRequest
from tests.test_models import VALID

# Sur GitHub, ffmpeg doit être là : un saut y passerait inaperçu.
needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None and not os.environ.get("CI"), reason="ffmpeg absent"
)
_SOUND = ["-f", "lavfi", "-i", "sine=frequency=440:duration=2"]
_IMAGE = ["-f", "lavfi", "-i", "color=c=blue:s=64x64:d=2:r=25"]


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)  # noqa: S603, S607


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "site"
    path.mkdir()
    return path


@pytest.fixture
def site(folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Site local, que le vrai programme de récupération est autorisé à joindre."""
    seen: list[str] = []

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            seen.append(self.path)

    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(folder))
    )
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    launcher = tmp_path / "launcher.py"
    root = Path(web_file.__file__).parents[1]
    launcher.write_text(
        f"import sys; sys.path.insert(0, {str(root)!r})\n"
        "from downloader import fetch\n"
        "fetch.is_public = lambda address: address == '127.0.0.1'\n"
        "sys.exit(fetch.main(sys.argv[1:]))\n"
    )
    monkeypatch.setattr(web_file, "FETCH", (sys.executable, str(launcher)))
    yield f"http://127.0.0.1:{server.server_port}", seen
    server.shutdown()
    server.server_close()


@pytest.fixture
def audio_dir(tmp_path: Path) -> Path:
    path = tmp_path / "audio"
    path.mkdir()
    return path


async def _run(audio_dir: Path, url: str, command: str = "download") -> list[dict[str, Any]]:
    request = TaskRequest(
        **{**VALID, "platform": "web", "url": url, "command": command, "item_id": "clip"}
    )
    return [event async for event in tasks.run(request, audio_dir=audio_dir)]


async def _found(audio_dir: Path, url: str) -> dict[str, Any]:
    events = await _run(audio_dir, url, "discover")
    assert events[-2]["total"] == 1
    return events[-2]["items"][0]


async def test_link_is_one_video_named_after_its_file(audio_dir: Path) -> None:
    video = await _found(audio_dir, "https://exemple.fr/a/Pr%C3%A9sentation%20v1.2.MP4?token=abc")

    assert video.pop("id")
    assert video == {
        "url": "https://exemple.fr/a/Pr%C3%A9sentation%20v1.2.MP4?token=abc",
        "title": "Présentation v1.2.MP4",
        "duration_s": None,
        "thumbnail_url": None,
        "caption": None,
        "published_at": None,
        "creator": None,
    }


async def test_identifier_is_stable_and_own_to_the_address(audio_dir: Path) -> None:
    async def identify(url: str) -> str:
        return (await _found(audio_dir, url))["id"]

    first = await identify("https://a.fr/video.mp4")
    assert first == await identify("https://a.fr/video.mp4")
    assert first != await identify("https://b.fr/video.mp4")
    # Accepté tel quel par la demande de téléchargement qui suivra.
    assert TaskRequest(**{**VALID, "item_id": first}).item_id == first


@needs_ffmpeg
@pytest.mark.parametrize("name", ["clip.mp4", "clip.mpg", "clip.mpeg", "clip.webm", "clip.mov"])
async def test_sound_is_extracted_in_the_usual_format(
    site: Any, folder: Path, audio_dir: Path, name: str
) -> None:
    _ffmpeg(*_IMAGE, *_SOUND, "-metadata", "title=Ma démo", str(folder / name))

    events = await _run(audio_dir, f"{site[0]}/{name}")

    assert events[-2]["type"] == "item_done", events[-2]
    produced = Path(events[-2]["audio_path"])
    assert [path for path in audio_dir.rglob("*") if path.is_file()] == [produced]
    probe = await asyncio.to_thread(
        subprocess.run, ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(produced)],
        capture_output=True, check=True,
    )  # fmt: skip
    (stream,) = json.loads(probe.stdout)["streams"]
    assert (stream["codec_name"], stream["channels"]) == ("mp3", 1)
    assert (stream["sample_rate"], stream["bit_rate"]) == ("16000", "32000")
    details = events[-2]["details"]
    assert details["duration_s"] == 2
    # Le format MPEG ne porte pas de titre : celui de la recherche reste.
    assert details["title"] == (None if name.startswith("clip.mp") and name != "clip.mp4"
                                else "Ma démo")  # fmt: skip


@needs_ffmpeg
async def test_silent_video_says_so(site: Any, folder: Path, audio_dir: Path) -> None:
    _ffmpeg(*_IMAGE, str(folder / "muet.mp4"))

    events = await _run(audio_dir, f"{site[0]}/muet.mp4")

    assert events[-2]["type"] == "item_failed"
    assert events[-2]["error"] == "cette vidéo n'a pas de son"
    assert events[-1]["returncode"] == 3


@needs_ffmpeg
async def test_content_that_is_not_a_video_is_refused(
    site: Any, folder: Path, audio_dir: Path
) -> None:
    (folder / "page.mp4").write_text("<html><body>Introuvable</body></html>")

    events = await _run(audio_dir, f"{site[0]}/page.mp4")

    assert events[-2]["error"] == "ce fichier n'est pas une vidéo lisible"


@needs_ffmpeg
@pytest.mark.parametrize(
    "kind", ["dash-fichier", "dash-site", "hls-fichier", "hls-site", "concat"]
)
async def test_disguised_playlist_opens_nothing(
    site: Any, folder: Path, audio_dir: Path, tmp_path: Path, kind: str
) -> None:
    """Le manifeste DASH est le témoin : sans la protection, ffmpeg lit le fichier désigné."""
    secret = tmp_path / "secret.mp4"
    _ffmpeg(*_SOUND, "-movflags", "frag_keyframe+empty_moov", str(secret))
    hls = "#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\n{}\n#EXT-X-ENDLIST\n"
    dash = (
        '<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static"'
        ' profiles="urn:mpeg:dash:profile:isoff-on-demand:2011"'
        ' mediaPresentationDuration="PT2S"><Period><AdaptationSet contentType="audio"'
        ' mimeType="audio/mp4"><Representation id="1" bandwidth="32000" codecs="mp4a.40.2">'
        "<BaseURL>{}</BaseURL></Representation></AdaptationSet></Period></MPD>"
    )
    text = {
        "dash-fichier": dash.format(f"file://{secret}"),
        "dash-site": dash.format(f"{site[0]}/appat.mp4"),
        "hls-fichier": hls.format(f"file://{secret}"),
        "hls-site": hls.format(f"{site[0]}/appat.ts"),
        "concat": f"ffconcat version 1.0\nfile '{secret}'\n",
    }[kind]
    (folder / "piege.mp4").write_text(text)

    events = await _run(audio_dir, f"{site[0]}/piege.mp4")

    assert events[-2]["type"] == "item_failed"
    assert events[-2]["error"] == "ce fichier n'est pas une vidéo lisible"
    assert not [path for path in site[1] if "appat" in path]


async def test_real_program_refuses_a_local_address(audio_dir: Path) -> None:
    """Sans doublure : le programme lancé en service applique bien le contrôle."""
    events = await _run(audio_dir, "http://127.0.0.1:9/v.mp4")

    assert events[-2]["error"] == "ce site est introuvable sur internet"
    assert not [path for path in audio_dir.rglob("*") if path.is_file()]


async def test_size_limit_is_a_setting(
    site: Any, folder: Path, audio_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (folder / "gros.mp4").write_bytes(b"x" * 1_100_000)
    monkeypatch.setenv("WEB_FILE_MAX_MB", "1")

    events = await _run(audio_dir, f"{site[0]}/gros.mp4")

    assert events[-2]["error"] == "ce fichier est trop gros (plus de 1 Mo)"


@pytest.mark.parametrize("value", ["", "0", "-5", "deux"])
def test_unusable_size_limit_is_refused(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("WEB_FILE_MAX_MB", value)
    with pytest.raises(ValueError, match="WEB_FILE_MAX_MB"):
        web_file.max_megabytes()


def test_size_limit_defaults_to_two_gigabytes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WEB_FILE_MAX_MB", raising=False)
    assert web_file.max_megabytes() == 2048


@needs_ffmpeg
async def test_duration_is_the_one_of_the_sound_obtained(
    site: Any, folder: Path, audio_dir: Path
) -> None:
    """Elle sert à tenir le plafond de dépense : l'en-tête d'un fichier peut mentir."""
    video = folder / "menteur.webm"
    _ffmpeg(*_IMAGE, *_SOUND, str(video))
    content = bytearray(video.read_bytes())
    # Champ « Duration » de Matroska : un nombre sur 8 octets, en millisecondes.
    place = content.index(b"\x44\x89\x88") + 3
    content[place : place + 8] = struct.pack(">d", 9e15)
    video.write_bytes(content)

    events = await _run(audio_dir, f"{site[0]}/menteur.webm")

    assert events[-2]["details"]["duration_s"] == 2


async def test_endless_reception_is_abandoned(
    audio_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un site qui n'en finit pas de répondre ne garde pas une place une heure."""
    sleeper = tmp_path / "sleeper.py"
    sleeper.write_text("import time; time.sleep(30)")
    monkeypatch.setattr(web_file, "FETCH", (sys.executable, str(sleeper)))
    monkeypatch.setattr(web_file, "RECEPTION_S", 0.2)

    events = await _run(audio_dir, "https://exemple.fr/v.mp4")

    assert events[-2]["error"] == "ce site est trop lent"


async def test_start_removes_the_leftovers_of_a_killed_service(
    audio_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = audio_dir / VALID["prefix"]
    left = folder / ".partiel-abc"
    left.mkdir(parents=True)
    (left / "recu").write_bytes(b"x")
    (folder / "v.mp3").write_bytes(b"son")

    monkeypatch.setenv("AUDIO_VOLUME_DIR", str(audio_dir))
    monkeypatch.delenv("YT_DLP_DIR", raising=False)
    async with app.router.lifespan_context(app):
        pass

    assert list(folder.iterdir()) == [folder / "v.mp3"]
