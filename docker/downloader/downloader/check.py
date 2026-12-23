"""Essai réel : télécharge l'audio d'une vidéo publique par plateforme.

`python -m downloader.check`, dans le conteneur. Sort en erreur si une seule
plateforme ne donne pas d'audio.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from downloader import tasks
from downloader.models import TaskRequest

# Publiques, courtes et anciennes, sauf TikTok. Si l'une disparaît, la remplacer.
_VIDEOS = {
    "youtube": ("https://www.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw"),
    "instagram": ("https://www.instagram.com/reel/CDUMkliABpa/", "CDUMkliABpa"),
    "tiktok": ("https://www.tiktok.com/@nasa/video/7722259756647288077", "7722259756647288077"),
}
_PREFIX = "00000000-0000-0000-0000-000000000000/v2/00000000-0000-0000-0000-000000000000/"
# Une plateforme refuse parfois une demande isolée : un second essai l'écarte.
RETRY_DELAY_S = 15


async def _try_once(platform: str, audio_dir: Path) -> str | None:
    """Raison de l'échec, ou None."""
    url, item_id = _VIDEOS[platform]
    request = TaskRequest.model_validate(
        {
            "task_id": f"check-{platform}",
            "platform": platform,
            "command": "download",
            "url": url,
            "item_id": item_id,
            "prefix": _PREFIX,
        }
    )
    reason: str | None = "aucun résultat"
    async for event in tasks.run(request, audio_dir=audio_dir):
        if event["type"] == "item_done":
            reason = None
        elif event["type"] == "item_failed":
            reason = event["error"]
    return reason


async def _check(platform: str, audio_dir: Path) -> bool:
    reason = await _try_once(platform, audio_dir)
    if reason is not None:
        await asyncio.sleep(RETRY_DELAY_S)
        reason = await _try_once(platform, audio_dir)
    sys.stdout.write(f"{platform} : {'ok' if reason is None else f'ÉCHEC — {reason}'}\n")
    return reason is None


async def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        results = await asyncio.gather(*(_check(name, Path(folder)) for name in _VIDEOS))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
