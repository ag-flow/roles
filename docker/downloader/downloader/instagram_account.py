"""Vidéos d'un compte Instagram, listées par gallery-dl.

yt-dlp ne sait plus le faire. Instagram ne montre cette liste qu'aux personnes
connectées : il faut les cookies d'un compte.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

LOGIN_REQUIRED = (
    "Instagram ne montre les vidéos d'un compte qu'aux personnes connectées : "
    "ajouter un compte Instagram, puis relancer"
)
_SESSION_REFUSED = (
    "Instagram refuse la connexion du compte enregistré : "
    "exporter de nouveau ses cookies, puis relancer"
)
_NAME = re.compile(r"[A-Za-z0-9._]{1,30}")
# « tagged » n'y est pas : ce sont les publications d'autres comptes.
_TABS = {"reels", "posts"}
# Premiers mots d'une adresse Instagram qui ne sont pas un nom de compte.
_RESERVED = {"p", "reel", "reels", "tv", "share", "stories", "explore", "accounts", "direct"}
_ERROR, _FILE = -1, 3
# Instagram allonge de 28 caractères le code des publications d'un compte privé.
_PRIVATE_SUFFIX = 28


class ListingError(Exception):
    """La liste n'a pas pu être lue en entier ; le message dit pourquoi."""


def account_name(url: str) -> str | None:
    """Nom du compte désigné par l'adresse ; None si elle désigne autre chose."""
    segments = [segment for segment in urlparse(url).path.split("/") if segment]
    if not segments or segments[0].lower() in _RESERVED or not _NAME.fullmatch(segments[0]):
        return None
    is_account = len(segments) == 1 or (len(segments) == 2 and segments[1] in _TABS)
    return segments[0] if is_account else None


def listing_args(name: str) -> list[str]:
    # Les publications et non l'onglet Reels : gallery-dl y ferait une demande
    # par vidéo, contre une par page ici. Un robot aussi bavard ferait bloquer
    # le compte. Limite connue : un Reel que son auteur a retiré de sa grille
    # n'apparaît que dans l'onglet Reels, et manque donc ici.
    return [
        *("--config-ignore", "--no-input", "--cache-file", ":memory:"),
        *("--option", "output.jsonl=true"),
        *("--dump-json", "--", f"https://www.instagram.com/{name}/posts/"),
    ]


def parse_videos(stdout: str) -> list[dict[str, Any]]:
    """Vidéos trouvées ; les photos sont écartées."""
    try:
        messages = [json.loads(line) for line in stdout.splitlines()]
    except json.JSONDecodeError as exc:
        raise ListingError("la liste du compte Instagram est illisible") from exc
    videos: dict[str, dict[str, Any]] = {}
    for kind, *content in messages:
        if kind == _ERROR:
            # Même après des pages réussies : une liste tronquée passerait pour
            # la chaîne entière.
            raise ListingError(_explain(content[0]))
        if kind == _FILE and content[1].get("video_url"):
            video = content[1]
            videos[video["shortcode"]] = _item(video)
    return list(videos.values())


def _item(video: dict[str, Any]) -> dict[str, Any]:
    caption = (video.get("description") or "").strip()
    title = caption.split("\n")[0][:200]
    duration = video.get("duration")
    date = str(video.get("date") or "")
    code = video["shortcode"]
    return {
        # L'identifiant de yt-dlp, qui servira à choisir la vidéo au téléchargement.
        "id": code[:-_PRIVATE_SUFFIX] if len(code) > _PRIVATE_SUFFIX else code,
        "url": f"https://www.instagram.com/p/{video['post_shortcode']}/",
        "title": title or None,
        "caption": caption or None,
        "duration_s": int(duration) if duration is not None else None,
        "published_at": f"{date.replace(' ', 'T')}Z" if date else None,
        "thumbnail_url": video.get("display_url"),
    }


def _explain(error: dict[str, Any]) -> str:
    message = str(error.get("message") or "raison inconnue")
    if "redirect to" in message or error.get("error") == "AuthRequired":
        return _SESSION_REFUSED
    if error.get("error") == "NotFoundError":
        return "ce compte Instagram est introuvable"
    return f"Instagram n'a pas donné la liste du compte : {message}"[:300]
