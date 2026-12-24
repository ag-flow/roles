"""Balayeur d'orphelins audio et garde disque (relais audio volume local).

Le scraper écrit l'audio dans un volume monté sur le host, et le worker de
transcription le supprime après une transcription réussie (tâche 4). Ce
qu'il laisse derrière lui : un job abandonné, un worker mort en cours de
traitement, un item `failed` définitivement. Un répertoire monté n'a aucun cycle de vie propre : sans ce
balayeur périodique, le disque de la VM dédiée se remplit et arrête tout
sans prévenir.

Un fichier est balayé si, et seulement si, il est À LA FOIS :
  1. plus vieux que `settings.audio_orphan_retention_h` ;
  2. absent de toute référence `audio_path` d'un transcription_job encore
     vivant (pending/claimed/processing).
Celui d'une vidéo transcrite suit sa propre durée, `settings.audio_done_retention_h`,
comptée depuis la fin de la transcription.
La condition 2 est celle qui porte la valeur : un fichier vieux mais
attendu par un job `pending` doit survivre, sinon le balayeur casse
précisément les retries que le worker préserve en gardant l'audio après un
échec (tâche 4).

Ce module porte aussi `check_disk_guard` : « n'admettre un job que s'il
reste de la place sur le volume audio » est une responsabilité disque de ce
volume, au même titre que le balayage — pas une responsabilité de
`scraper_orchestrator.py`, qui construit et lance des conteneurs.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import shutil
from pathlib import Path
from typing import Any

import asyncpg
import structlog

from role_builder.config import settings

log = structlog.get_logger(__name__)

# Statuts dont l'audio doit SURVIVRE quel que soit son âge : un retry doit
# retrouver le fichier (cf. tâche 4, qui garde l'audio sur échec pour cette
# raison). `done`, `failed` et `cancelled` sont hors de cette liste
# délibérément — un job `failed` définitif est précisément un des cas que ce
# balayeur doit nettoyer (cf. en-tête de module).
_LIVE_JOB_STATUSES = ("pending", "claimed", "processing")

_FETCH_LIVE_AUDIO_PATHS_SQL = (
    "SELECT audio_path FROM transcription_jobs WHERE status = ANY($1::text[])"
)

_FETCH_DONE_AUDIO_PATHS_SQL = """
    SELECT audio_path FROM transcription_jobs
    WHERE status = 'done' AND (completed_at < $1) = $2
"""

_BYTES_PER_GB = 1024**3


async def _db_fetch_live_audio_paths(*, pool: asyncpg.Pool) -> set[str]:
    """Chemins audio référencés par un transcription_job encore vivant.

    Ne lit QUE transcription_jobs : c'est la seule table dont une ligne
    pilote encore une reprise sur ce fichier après le passage du scraper
    (source_items.audio_path reste pour l'historique, mais ne gouverne plus
    aucun retry).
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(_FETCH_LIVE_AUDIO_PATHS_SQL, list(_LIVE_JOB_STATUSES))
    return {row["audio_path"] for row in rows}


async def _db_fetch_done_audio_paths(
    *, cutoff: dt.datetime, expired: bool, pool: asyncpg.Pool
) -> set[str]:
    """Audios des vidéos transcrites avant `cutoff` (`expired`), ou depuis."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(_FETCH_DONE_AUDIO_PATHS_SQL, cutoff, expired)
    return {row["audio_path"] for row in rows}


def _file_sweep_orphans(
    *, audio_dir: Path, cutoff: dt.datetime, keep: set[str], expired: set[str]
) -> tuple[int, int, int]:
    """Parcours et suppression, bloquants par nature (os.walk + stat + unlink).

    Retourne `(supprimés, octets_récupérés, sautés)`.

    DOIT être appelé via `asyncio.to_thread` par l'appelant : jamais en
    direct depuis une coroutine. Le linter ASYNC240 ne voit pas à travers cet
    appel de fonction — ce n'est pas lui qui détecterait l'oubli, d'où ce
    rappel explicite au lieu de compter sur l'outillage.
    """
    deleted = 0
    reclaimed_bytes = 0
    skipped = 0
    if not audio_dir.exists():
        return deleted, reclaimed_bytes, skipped
    for path in audio_dir.rglob("*"):
        # Le worker de transcription supprime l'audio sur CE MÊME arbre après
        # un succès (tâche 4) : entre le `is_file()` et le `unlink()` ci-
        # dessous, le fichier peut disparaître sous nos pieds. Sans ce
        # try/except par fichier, le premier `FileNotFoundError` remonterait à
        # travers `to_thread` et abandonnerait le balayage ENTIER jusqu'au run
        # suivant — un balayeur qui s'arrête au premier fichier disparu ne
        # balaie pas. On attrape `OSError` (et non la seule
        # `FileNotFoundError`) pour couvrir aussi un droit retiré ou un
        # montage qui s'en va en cours de parcours : la bonne réponse est la
        # même, passer au fichier suivant. Repli volontaire, donc, et compté
        # dans `skipped` pour qu'il reste visible au lieu d'être silencieux.
        try:
            if not path.is_file() or str(path) in keep:
                continue
            stat = path.stat()
            mtime = dt.datetime.fromtimestamp(stat.st_mtime, tz=dt.UTC)
            if mtime >= cutoff and str(path) not in expired:
                continue
            size = stat.st_size
            # missing_ok : course avec le worker, cf. ci-dessus. Un fichier
            # déjà parti est le résultat voulu, pas une erreur.
            path.unlink(missing_ok=True)
        except OSError:
            skipped += 1
            continue
        deleted += 1
        reclaimed_bytes += size
    return deleted, reclaimed_bytes, skipped


async def _is_disk_low() -> bool:
    try:
        return await asyncio.to_thread(_free_disk_gb) < settings.audio_min_free_gb
    except OSError:
        # Volume illisible : `check_disk_guard` le signale déjà et arrête la file.
        return False


async def sweep_orphan_audio(*, now: dt.datetime, pool: asyncpg.Pool) -> int:
    """Supprime les fichiers audio orphelins du volume local.

    Retourne le nombre de fichiers supprimés. `now` est injecté par
    l'appelant (scheduler) plutôt que lu via `dt.datetime.now()` ici — un
    test qui dépend de l'horloge échoue un jour sur cent (skill tests).
    """
    cutoff = now - dt.timedelta(hours=settings.audio_orphan_retention_h)
    done_cutoff = now - dt.timedelta(hours=settings.audio_done_retention_h)
    if await _is_disk_low():
        # Un audio déjà transcrit ne sert plus : le garder arrêterait les
        # téléchargements de tout le monde (`check_disk_guard`).
        done_cutoff = now
        log.warning("audio_sweeper.disk_low_done_audio_dropped")
    keep = await _db_fetch_live_audio_paths(pool=pool)
    keep |= await _db_fetch_done_audio_paths(cutoff=done_cutoff, expired=False, pool=pool)
    expired = await _db_fetch_done_audio_paths(cutoff=done_cutoff, expired=True, pool=pool)
    audio_dir = Path(settings.audio_volume_dir)
    deleted, reclaimed_bytes, skipped = await asyncio.to_thread(
        _file_sweep_orphans, audio_dir=audio_dir, cutoff=cutoff, keep=keep, expired=expired
    )
    # Décision journalisée uniquement si elle a eu un effet : une ligne par
    # run à vide noierait la seule qui compte (skill observability-logs).
    if deleted:
        log.info(
            "audio_sweeper.orphans_removed",
            deleted=deleted,
            reclaimed_bytes=reclaimed_bytes,
            retention_h=settings.audio_orphan_retention_h,
        )
    # Événement SÉPARÉ, pas un champ de la ligne ci-dessus : un saut peut
    # arriver sans aucune suppression (et inversement), et ces sauts doivent
    # rester filtrables seuls — quelques-uns sont la course normale avec le
    # worker, un volume soudain élevé signale un problème de droits ou de
    # montage. `warning` et non `info` : aucun saut n'est attendu en régime
    # établi.
    if skipped:
        log.warning("audio_sweeper.orphans_skipped", skipped=skipped)
    return deleted


def _free_disk_gb() -> float:
    """Go libres sur le volume audio. Bloquant (statvfs) : à appeler via
    `asyncio.to_thread`, jamais directement depuis une coroutine."""
    usage = shutil.disk_usage(settings.audio_volume_dir)
    return usage.free / _BYTES_PER_GB


async def check_disk_guard() -> tuple[str, dict[str, Any], str] | None:
    """Garde disque avant de prendre un nouveau job scraper.

    Retourne `(message_erreur, champs_a_journaliser, nom_d_event)` si aucun job
    ne doit partir — répertoire inaccessible ou espace sous le seuil —
    sinon `None`. Ne journalise rien ici : l'appelant
    (`scraper_orchestrator`) décide seul du log et de la pause, pour
    n'avoir qu'une ligne de décision par refus plutôt que deux (une ici, une
    là) qui diraient la même chose.

    Le nom d'event fait partie du retour, et n'est PAS choisi par l'appelant :
    les deux refus sont deux modes de défaillance distincts, qui appellent
    deux réponses opérationnelles distinctes (réparer un montage ≠ libérer du
    disque). Un nom unique les rendrait indiscernables par un filtre
    d'alerte, qui ne sait trier que sur `event` — pas sur la présence d'un
    champ. C'est l'appelant qui journalise, mais c'est cette fonction qui
    sait lequel des deux cas s'est produit.
    """
    try:
        free_gb = await asyncio.to_thread(_free_disk_gb)
    except OSError as exc:
        # audio_volume_dir illisible ou absent DEPUIS CE PROCESSUS (hors de
        # son contrôle : droits, montage manquant) — on ne sait donc pas
        # s'il reste de la place. Ne rien prendre plutôt que d'avancer
        # sur une garde qu'on ne peut pas vérifier (fail closed).
        err = (
            f"garde disque indisponible : {settings.audio_volume_dir} "
            f"inaccessible depuis l'orchestrateur ({exc}) — file en pause "
            "plutôt que de tourner sans visibilité sur l'espace restant"
        )
        return (
            err,
            {"audio_volume_dir": settings.audio_volume_dir},
            "orchestrator.disk_guard_unavailable",
        )
    if free_gb < settings.audio_min_free_gb:
        err = (
            f"espace disque insuffisant sur {settings.audio_volume_dir} : "
            f"{free_gb:.1f} Go libres < {settings.audio_min_free_gb} Go requis "
            "(fail closed : refus du job plutôt que de remplir le disque en silence)"
        )
        return (
            err,
            {"free_gb": round(free_gb, 1), "min_free_gb": settings.audio_min_free_gb},
            "orchestrator.disk_space_low",
        )
    return None
