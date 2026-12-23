# 03 — Téléchargeur : service et contrat

> Réécrit le 2026-12-23. Remplace les trois images one-shot (`docker run`, une par plateforme) par
> **un service permanent**, `docker/downloader`. La version précédente est dans l'historique git.

## Ce qu'il fait

Il reçoit l'adresse d'une vidéo ou d'une chaîne et rend, selon la commande, la **liste des vidéos**
(`discover`) ou un **fichier audio** (`download`) déposé sur le volume audio partagé.

Un seul programme et un seul yt-dlp. Chaque plateforme n'est qu'un petit module de réglages
(`downloader/platforms/`) : une nouvelle version de yt-dlp met les trois à jour d'un coup.

| Plateforme | Vidéo | Chaîne ou compte |
|---|---|---|
| YouTube | oui, Shorts compris | oui (100 vidéos par défaut) |
| TikTok | oui | oui (100 vidéos par défaut) |
| Instagram | oui (publication, Reel) | **non** : yt-dlp le déclare en panne, refus immédiat |

Audio produit : mp3 mono, 16 kHz, 32 kbit/s, soit environ 14 Mo par heure.

Sur TikTok, l'audio est extrait de la **vidéo**. La piste « audio » séparée est le morceau associé à
la vidéo, pas forcément sa voix.

## Isolation

- Aucun accès à Docker, à la base ni au frontend ; aucun port publié. Le backend le joint par le
  réseau `downloads`, réservé à eux deux. C'est ce réseau qui tient lieu d'authentification.
- Un processus par tâche, tué avec sa descendance si le backend raccroche ou au bout d'une heure.
- Seules les adresses des trois plateformes sont acceptées, et seuls leurs extracteurs yt-dlp sont
  actifs : l'extracteur générique suivrait une redirection vers le réseau interne.
- Les cookies arrivent dans le corps de la demande, passent par un fichier 0600 effacé en fin de
  tâche, et n'apparaissent ni dans les journaux ni dans les refus.

## Contrat

### `POST /tasks`

```json
{
  "task_id": "uuid du scraping_job",
  "platform": "youtube | instagram | tiktok",
  "command": "discover | download",
  "url": "https://...",
  "item_id": "identifiant de la vidéo (download)",
  "prefix": "{tenant_id}/v2/{source_id}/ (download)",
  "max_items": 100,
  "cookies_b64": "cookies.txt en base64, facultatif"
}
```

Un champ inconnu ou invalide donne un `422`, sans recopie de la saisie.

Réponse `200`, `application/x-ndjson`, un événement par ligne :

```json
{"type": "started", "task_id": "..."}
{"type": "progress", "item_id": "...", "phase": "running"}
{"type": "discovered", "total": 2, "items": [{"id": "...", "url": "...", "title": "...", "duration_s": 812, "published_at": "...", "thumbnail_url": "..."}]}
{"type": "item_done", "item_id": "...", "audio_path": "...", "metadata": {"size_bytes": 14523412, "format": "mp3"}}
{"type": "item_failed", "item_id": "...", "error": "cette vidéo n'a pas de son"}
{"type": "error", "error": "..."}
{"type": "_exit", "returncode": 0}
```

- `progress` est un signe de vie, toutes les 20 s. Au bout de 60 s de silence, le backend tient la
  tâche pour morte.
- `_exit` est **toujours** le dernier événement : `0` réussi, `2` tâche échouée, `3` vidéo échouée.
  Un flux qui s'arrête sans lui est une tâche interrompue.
- Le fichier final, `{AUDIO_VOLUME_DIR}/{prefix}{item_id}.mp3`, apparaît par renommage : jamais de
  fichier partiel, et un échec ne touche pas l'audio d'un passage précédent.

### `GET /health`

`200 {"status": "ok", "yt_dlp": "<version>"}`, ou `503` si le volume audio n'est pas accessible en
écriture.

## Côté backend

- `services/scraper_orchestrator.py` prend les `scraping_jobs` dans l'ordre d'arrivée, au plus
  `MAX_CONCURRENT_SCRAPERS` à la fois.
- `services/download_request.py` construit la demande. L'adresse de chaque vidéo est conservée à la
  découverte (`source_items.url`, migration 0018).
- `services/downloader_client.py` lit le flux.
- Un échec porte sa raison : sur la vidéo (`source_items.error`), ou dans `error` de
  `roles__request_status` si c'est la découverte qui échoue.

## Comptes

**Facultatifs.** Sans compte, le téléchargement se fait en anonyme. Avec un compte, ses cookies sont
utilisés ; ils servent aux vidéos qui demandent d'être connecté. L'utilisateur dépose son
`cookies.txt` dans « Ajouter un compte ».

Pas de connexion par OAuth : yt-dlp ne la prend plus en charge pour YouTube.

## Mise à jour de yt-dlp

La version est figée dans `docker/downloader/uv.lock`. Pour en changer :
`uv lock --upgrade-package yt-dlp --upgrade-package yt-dlp-ejs --upgrade-package deno`.

`python -m downloader.check`, dans le conteneur, télécharge une vraie vidéo par plateforme et sort en
erreur si l'une échoue. Il se lance **sur le serveur** : YouTube bloque les machines de GitHub. La
mise à jour hebdomadaire automatique reste à mettre en place (`docs/operations/ci.md`).
