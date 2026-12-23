"""Lancement de yt-dlp : un processus par tâche, tué avec toute sa descendance."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import os
import re
import signal
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass

YT_DLP: tuple[str, ...] = (sys.executable, "-m", "yt_dlp")

_COMMON_ARGS = ("--ignore-config", "--no-warnings", "--no-progress", "--socket-timeout", "30")
_COOKIES_HEADER = b"# Netscape HTTP Cookie File"
_NO_SOUND = "unable to obtain file audio codec"
_MAX_REASON = 300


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


def _reason(returncode: int, stderr: str) -> str:
    if returncode == 0:
        return ""
    if _NO_SOUND in stderr:
        return "cette vidéo n'a pas de son"
    errors = [line for line in stderr.splitlines() if line.startswith("ERROR:")]
    if not errors:
        return f"yt-dlp a échoué (code {returncode})"
    # yt-dlp ajoute à ses erreurs une invitation à lui signaler le problème.
    reason = re.split(r"[;.]\s+please report this issue", errors[-1])[0]
    return reason.removeprefix("ERROR:").strip()[:_MAX_REASON]


async def run_yt_dlp(args: list[str]) -> Result:
    """Exécute yt-dlp jusqu'au bout. Annulée, la coroutine tue le processus."""
    process = await asyncio.create_subprocess_exec(
        *YT_DLP,
        *_COMMON_ARGS,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        # Groupe à part : tuer yt-dlp seul laisserait tourner son ffmpeg.
        start_new_session=True,
    )
    try:
        stdout, stderr = await process.communicate()
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
    returncode = process.returncode or 0
    return Result(
        returncode=returncode,
        stdout=stdout.decode("utf-8", errors="replace"),
        reason=_reason(returncode, stderr.decode("utf-8", errors="replace")),
    )
