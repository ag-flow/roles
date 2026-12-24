"""Mise à jour hebdomadaire de yt-dlp, essayée avant d'être adoptée.

Les plateformes changent sans prévenir et seul un yt-dlp récent les suit. La
nouvelle version s'installe à côté de celle qui tourne et ne la remplace que si
elle télécharge une vraie vidéo sur chaque plateforme. L'essai a lieu ici, et
non sur GitHub, parce que YouTube bloque les machines de GitHub.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import structlog

from downloader import check, runner

log = structlog.get_logger(__name__)

IMAGE = runner.active
STAMP = "dernier-essai"
_ADOPTED = "actif"
_TRIAL_PREFIX = "version-"

# Lundi, 4 h UTC : personne n'attend de téléchargement.
_WEEKDAY, _HOUR = 0, 4
_POLL_S = 3600.0
# Laisse passer un redémarrage en boucle, qui relancerait l'essai à chaque fois.
_STARTUP_DELAY_S = 120.0
_COMMAND_TIMEOUT_S = 600.0
_MAX_REASON = 300


class UpdateError(RuntimeError):
    """La nouvelle version n'a pas été adoptée ; le message dit pourquoi."""


async def _run(*command: str) -> str:
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        async with asyncio.timeout(_COMMAND_TIMEOUT_S):
            stdout, stderr = await process.communicate()
    except TimeoutError as exc:
        raise UpdateError(f"délai dépassé : {Path(command[0]).name}") from exc
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    if process.returncode != 0:
        reason = stderr.decode("utf-8", errors="replace").strip()[-_MAX_REASON:]
        raise UpdateError(f"échec de {Path(command[0]).name} : {reason}")
    return stdout.decode("utf-8", errors="replace").strip()


async def _install(folder: Path) -> None:
    """Installe la dernière version publiée dans un environnement à elle."""
    # L'interpréteur du système, pas celui de l'image applicative : le nouvel
    # environnement ne doit rien emprunter à celui qu'il remplacera.
    base_python = os.path.realpath(sys.executable)  # noqa: ASYNC240
    await _run("uv", "venv", "--no-config", "--no-project", "--python", base_python, str(folder))
    # Paquets déjà construits seulement : une archive source exécuterait son
    # propre code dès l'installation.
    await _run(
        *("uv", "pip", "install", "--no-config", "--no-cache", "--only-binary", ":all:"),
        *("--python", str(folder / "bin" / "python"), "yt-dlp[default,deno]"),
        # Suit la même mise à jour, mais sans essai : lister un compte Instagram
        # demande des cookies, que ce service ne garde pas.
        "gallery-dl",
    )


async def _load(folder: Path) -> runner.YtDlp:
    command = (str(folder / "bin" / "python"), "-m", "yt_dlp")
    try:
        return runner.YtDlp(command, await _run(*command, "--version"))
    except OSError as exc:
        raise UpdateError(f"version inutilisable : {exc}") from exc


def _is_newer(candidate: runner.YtDlp, reference: runner.YtDlp) -> bool:
    def key(version: str) -> list[int]:
        # « 2026.02.04 » et « 2026.2.4 » désignent la même version.
        return [int(part) for part in re.findall(r"\d+", version)]

    return key(candidate.version) > key(reference.version)


async def activate(folder: Path) -> None:
    """Reprend la version adoptée, sauf si l'image en apporte une plus récente."""
    runner.active = IMAGE
    adopted = folder / _ADOPTED
    if adopted.is_symlink():  # noqa: ASYNC240
        try:
            # Chemin réel : l'adoption suivante déplacera le lien.
            candidate = await _load(adopted.resolve())  # noqa: ASYNC240
        except UpdateError as exc:
            # Repli volontaire : mieux vaut la version de l'image qu'un service arrêté.
            log.error("yt_dlp.adopted_version_broken", reason=str(exc), kept=IMAGE.version)
        else:
            if _is_newer(candidate, IMAGE):
                runner.active = candidate
    log.info("yt_dlp.active", version=runner.active.version)


def _purge(folder: Path) -> None:
    adopted = os.path.realpath(folder / _ADOPTED)
    for old in folder.glob(f"{_TRIAL_PREFIX}*"):
        if str(old.resolve()) != adopted:
            shutil.rmtree(old, ignore_errors=True)


def _adopt(folder: Path, chosen: Path) -> None:
    # Renommage atomique : une coupure laisse l'ancien lien, jamais aucun.
    link = folder / f"{_ADOPTED}.nouveau"
    link.unlink(missing_ok=True)
    link.symlink_to(chosen.name)
    link.replace(folder / _ADOPTED)


@contextlib.contextmanager
def _on_trial(candidate: runner.YtDlp) -> Iterator[None]:
    token = runner.trial.set(candidate)
    try:
        yield
    finally:
        runner.trial.reset(token)


async def update(folder: Path) -> None:
    """Installe la dernière version, l'essaie, et ne l'adopte que si tout passe."""
    # Avant l'installation, pas après l'adoption : un téléchargement en cours se
    # sert encore de la version qui vient d'être remplacée.
    await asyncio.to_thread(_purge, folder)
    chosen = Path(tempfile.mkdtemp(prefix=_TRIAL_PREFIX, dir=folder))
    adopted = False
    try:
        await _install(chosen)
        candidate = await _load(chosen)
        if not _is_newer(candidate, runner.active):
            log.info("yt_dlp.up_to_date", version=runner.active.version)
            return
        with _on_trial(candidate):
            results = await check.run()
        failures = [f"{name} : {reason}" for name, reason in results.items() if reason]
        if failures:
            raise UpdateError(f"version {candidate.version} refusée — {' ; '.join(failures)}")
        _adopt(folder, chosen)
        adopted = True
        log.info("yt_dlp.updated", previous=runner.active.version, version=candidate.version)
        runner.active = candidate
    finally:
        if not adopted:
            await asyncio.to_thread(shutil.rmtree, chosen, ignore_errors=True)


async def attempt(folder: Path) -> None:
    """Une tentative, réussie ou non : la suivante attend le lundi d'après."""
    try:
        await update(folder)
    except (UpdateError, OSError) as exc:
        log.error("yt_dlp.update_failed", reason=str(exc), kept=runner.active.version)
    # Après la tentative : interrompue par un redéploiement, elle sera refaite.
    try:
        (folder / STAMP).touch()
    except OSError as exc:
        # Non rattrapée, elle arrêterait la boucle pour de bon ; là, on réessaie dans une heure.
        log.error("yt_dlp.stamp_failed", reason=str(exc))


def is_due(folder: Path, *, now: datetime) -> bool:
    """Vrai si aucune tentative n'a eu lieu depuis le dernier lundi matin."""
    monday = (now - timedelta(days=(now.weekday() - _WEEKDAY) % 7)).replace(
        hour=_HOUR, minute=0, second=0, microsecond=0
    )
    if monday > now:
        monday -= timedelta(days=7)
    try:
        last = datetime.fromtimestamp((folder / STAMP).stat().st_mtime, UTC)
    except FileNotFoundError:
        return True
    return last < monday


async def run_weekly(folder: Path) -> None:
    """Boucle de fond du service."""
    await asyncio.sleep(_STARTUP_DELAY_S)
    while True:
        # Interrogé chaque heure plutôt qu'endormi jusqu'au lundi : le conteneur
        # redémarre souvent, et un lundi manqué se rattrape ainsi de lui-même.
        if is_due(folder, now=datetime.now(UTC)):
            await attempt(folder)
        await asyncio.sleep(_POLL_S)
