"""Lancement des outils : un processus par tâche, tué avec toute sa descendance."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import os
import re
import signal
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from importlib.metadata import version

_COMMON_ARGS = ("--ignore-config", "--no-warnings", "--no-progress", "--socket-timeout", "30")
_COOKIES_HEADER = b"# Netscape HTTP Cookie File"
_NO_SOUND = "unable to obtain file audio codec"
_MAX_REASON = 300
_READ_BYTES = 65536

# Reçoit chaque ligne de la réponse dès qu'elle est écrite.
OnLine = Callable[[str], None]


@dataclass(frozen=True)
class YtDlp:
    """Un yt-dlp installé. Le premier mot de la commande est son interpréteur."""

    command: tuple[str, ...]
    version: str


# Celui des téléchargements ; `updater` le remplace. Au départ, celui de l'image.
active = YtDlp((sys.executable, "-m", "yt_dlp"), version("yt-dlp"))
# Propre à la tâche qui le pose : pendant l'essai d'une nouvelle version, les
# téléchargements en cours gardent la version active.
trial: ContextVar[YtDlp | None] = ContextVar("trial", default=None)


def current() -> YtDlp:
    """Le yt-dlp à employer dans la tâche en cours."""
    return trial.get() or active


class CookiesError(ValueError):
    """Le fichier de cookies reçu n'est pas lisible."""


@dataclass(frozen=True)
class Result:
    """Fin d'un yt-dlp. `reason` est vide en cas de succès."""

    returncode: int
    stdout: str
    reason: str


@contextlib.contextmanager
def cookies_args(cookies_b64: str | None) -> Iterator[list[str]]:
    """Options yt-dlp des cookies, dans un fichier 0600 effacé à la sortie."""
    if not cookies_b64:
        yield []
        return
    try:
        content = base64.b64decode(cookies_b64, validate=True)
    except ValueError as exc:
        raise CookiesError("cookies illisibles") from exc
    if not content.startswith(b"# "):
        content = _COOKIES_HEADER + b"\n" + content
    descriptor, path = tempfile.mkstemp(prefix="cookies-")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
        yield ["--cookies", path]
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)


_UNKNOWN_ADDRESS = "No suitable extractor found"


def _reason(returncode: int, stderr: str) -> str:
    if returncode == 0:
        return ""
    if _NO_SOUND in stderr:
        return "cette vidéo n'a pas de son"
    if _UNKNOWN_ADDRESS in stderr:
        return "cette adresse n'est ni une vidéo ni une chaîne"
    errors = [line for line in stderr.splitlines() if line.startswith("ERROR:")]
    if not errors:
        return f"yt-dlp a échoué (code {returncode})"
    # yt-dlp ajoute à ses erreurs une invitation à lui signaler le problème.
    reason = re.split(r"[;.]\s+please report this issue", errors[-1])[0]
    return reason.removeprefix("ERROR:").strip()[:_MAX_REASON]


async def run_yt_dlp(args: list[str], on_line: OnLine | None = None) -> Result:
    """Exécute yt-dlp jusqu'au bout. Annulée, la coroutine tue le processus."""
    returncode, stdout, stderr = await execute(
        [*current().command, *_COMMON_ARGS, *args], on_line
    )
    return Result(returncode=returncode, stdout=stdout, reason=_reason(returncode, stderr))


async def run_gallery_dl(args: list[str], on_line: OnLine | None = None) -> Result:
    """Exécute gallery-dl, qui écrit ses erreurs dans sa réponse et non à part."""
    returncode, stdout, stderr = await execute([*_gallery_dl(), *args], on_line)
    if returncode == 0 and stdout.strip():
        return Result(returncode=0, stdout=stdout, reason="")
    reason = stderr.strip().splitlines()[-1][:_MAX_REASON] if stderr.strip() else "aucune réponse"
    reason = f"gallery-dl a échoué : {reason}"
    return Result(returncode=returncode or 1, stdout=stdout, reason=reason)


def _gallery_dl() -> list[str]:
    python = current().command[0]
    # Installé à côté de yt-dlp par la mise à jour hebdomadaire. Une version
    # adoptée avant son arrivée ne l'a pas : c'est alors celui de l'image.
    if not os.path.isfile(os.path.join(os.path.dirname(python), "gallery-dl")):
        python = sys.executable
    return [python, "-m", "gallery_dl"]


async def execute(
    command: list[str], on_line: OnLine | None = None
) -> tuple[int, str, str]:
    """Code de sortie, réponse et erreurs. Annulée, la coroutine tue le processus."""
    # Son moteur JavaScript est installé à côté de lui, et doit passer avant
    # celui d'une autre version.
    path = os.pathsep.join([os.path.dirname(command[0]), os.environ.get("PATH", os.defpath)])
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "PATH": path},
        # Groupe à part : tuer yt-dlp seul laisserait tourner son ffmpeg.
        start_new_session=True,
    )
    try:
        stdout, stderr = await asyncio.gather(
            _read_lines(process.stdout, on_line), process.stderr.read()
        )
        await process.wait()
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
    return (
        process.returncode or 0,
        stdout.decode("utf-8", errors="replace"),
        stderr.decode("utf-8", errors="replace"),
    )


async def _read_lines(stream: asyncio.StreamReader, on_line: OnLine | None) -> bytes:
    """Lit tout, en signalant chaque ligne complète."""
    # Par blocs et non par `readline`, qui échoue au-delà de 64 Ko : la fiche
    # d'une seule vidéo les dépasse.
    received = bytearray()
    line_start = 0
    while chunk := await stream.read(_READ_BYTES):
        search_from = len(received)
        received += chunk
        while on_line and (line_end := received.find(b"\n", search_from)) >= 0:
            on_line(received[line_start:line_end].decode("utf-8", errors="replace"))
            line_start = search_from = line_end + 1
    return bytes(received)
