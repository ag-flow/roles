"""Fichier vidéo hébergé sur un site quelconque, désigné par son lien direct.

Sans yt-dlp : son extracteur générique visiterait n'importe quelle adresse, réseau
interne compris. `fetch` reçoit le fichier, ffmpeg en tire le son.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit

from downloader import fetch
from downloader.runner import OnLine, Result, execute

# `-I` : le programme ne charge que la bibliothèque standard, rien du dossier courant.
FETCH: tuple[str, ...] = (sys.executable, "-I", str(Path(fetch.__file__)))
_DEFAULT_MAX_MB = 2048
_MAX_TITLE = 300
# Le contenu vient d'un inconnu. Sans ces deux listes, une liste de lecture déguisée en
# .mp4 ferait ouvrir à ffmpeg d'autres adresses, ou des fichiers du service.
_SAFE_INPUT = (
    "-protocol_whitelist", "file",
    "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mpeg,mpegts,mpegvideo",
)  # fmt: skip
_NOT_A_VIDEO = "ce fichier n'est pas une vidéo lisible"
_DETAILS = "details.json"


def max_megabytes() -> int:
    """Taille maximale acceptée (`WEB_FILE_MAX_MB`), en mégaoctets."""
    value = os.environ.get("WEB_FILE_MAX_MB", str(_DEFAULT_MAX_MB))
    if not value.isdecimal() or int(value) == 0:
        raise ValueError(f"WEB_FILE_MAX_MB doit être un nombre entier positif, reçu {value!r}")
    return int(value)


def describe_link(url: str) -> dict[str, Any]:
    """La vidéo d'un lien, sans appeler le site."""
    return {
        # Tiré de l'adresse entière : deux sites peuvent nommer leur fichier pareil.
        "id": hashlib.sha256(url.encode()).hexdigest()[:32],
        "url": url,
        "title": PurePosixPath(unquote(urlsplit(url).path)).name,
        "duration_s": None,
        "thumbnail_url": None,
        "caption": None,
        "published_at": None,
        # Pas le nom du site : il rapprocherait des vidéos sans rapport.
        "creator": None,
    }


async def obtain(args: list[str], _on_line: OnLine | None = None) -> Result:
    """Reçoit le fichier de `args[0]` et en écrit le son dans le dossier `args[1]`."""
    url, workdir = args[0], Path(args[1])
    received = workdir / "recu"
    returncode, _, reason = await execute([*FETCH, url, str(received), str(max_megabytes())])
    if returncode != 0:
        return _failure(reason.strip() or "fichier non reçu")
    source = [*_SAFE_INPUT, "-i", f"file:{received}"]
    returncode, sheet, _ = await execute(
        [
            _program("ffprobe"), "-v", "fatal", *source, "-of", "json",
            "-show_entries", "stream=codec_type:format=duration:format_tags=title",
        ]
    )  # fmt: skip
    if returncode != 0:
        return _failure(_NOT_A_VIDEO)
    probe = json.loads(sheet)
    kinds = {stream.get("codec_type") for stream in probe.get("streams", [])}
    if "audio" not in kinds:
        return _failure("cette vidéo n'a pas de son" if "video" in kinds else _NOT_A_VIDEO)
    (workdir / _DETAILS).write_text(json.dumps(_details(probe)), encoding="utf-8")
    returncode, _, _ = await execute(
        [
            _program("ffmpeg"), "-nostdin", "-v", "fatal", *source, "-vn", "-sn", "-dn",
            "-ac", "1", "-ar", "16000", "-b:a", "32k", str(workdir / "audio.mp3"),
        ]
    )  # fmt: skip
    return _failure(_NOT_A_VIDEO) if returncode != 0 else Result(0, "", "")


def read_details(workdir: Path) -> dict[str, Any] | None:
    """Titre et durée inscrits dans le fichier ; None s'il n'a pas pu être lu."""
    sheet = workdir / _DETAILS
    return json.loads(sheet.read_text(encoding="utf-8")) if sheet.is_file() else None


def _details(probe: dict[str, Any]) -> dict[str, Any]:
    entry = probe.get("format", {})
    # Matroska écrit ses étiquettes en majuscules.
    tags = {name.lower(): value for name, value in entry.get("tags", {}).items()}
    duration = entry.get("duration")
    return {
        "title": tags.get("title", "").strip()[:_MAX_TITLE] or None,
        "duration_s": round(float(duration)) if duration else None,
    }


def _failure(reason: str) -> Result:
    return Result(returncode=1, stdout="", reason=reason)


def _program(name: str) -> str:
    return shutil.which(name) or name
