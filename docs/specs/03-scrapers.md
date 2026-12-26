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
| YouTube | oui, Shorts compris | oui, en entier |
| TikTok | oui | oui, en entier |
| Instagram | oui (publication, Reel) | oui, en entier, **avec un compte enregistré** |
| `web` : fichier d'un site quelconque | oui, par son lien direct (`.mp4`, `.m4v`, `.mpeg`, `.mpg`, `.mov`, `.webm`) | non |

`web` se passe de yt-dlp (`downloader/web_file.py`) : la recherche rend une seule vidéo sans appeler le
site, le téléchargement reçoit le fichier (`downloader/fetch.py`) puis ffmpeg en tire le son. Titre : celui
du fichier, sinon son nom. Taille maximale : `WEB_FILE_MAX_MB`, 2048 par défaut, comptée pendant la
réception. Celle-ci est abandonnée au bout de 20 minutes, sous 50 Ko/s en moyenne passé la première
minute, ou s'il reste moins de 2 Go sur le volume. Aucun compte, aucun cookie.

La liste d'un compte Instagram vient de **gallery-dl** (`downloader/instagram_account.py`) : yt-dlp ne
sait plus la lire, et Instagram la réserve aux personnes connectées. Seules les vidéos sont gardées,
pas les photos. Un Reel que son auteur a retiré de sa grille manque : il n'est que dans l'onglet Reels,
que gallery-dl lit vidéo par vidéo, au risque de faire bloquer le compte. Une demande toutes les 6 à 12 s, par page de publications : plusieurs minutes pour un
gros compte, une heure au plus. Une liste interrompue en route est un échec, jamais une chaîne plus
courte. Le compte employé s'expose à un blocage par Instagram : en prendre un secondaire.

Audio produit : mp3 mono, 16 kHz, 32 kbit/s, soit environ 14 Mo par heure.

Sur TikTok, l'audio est extrait de la **vidéo**. La piste « audio » séparée est le morceau associé à
la vidéo, pas forcément sa voix.

## Isolation

- Aucun accès à Docker, à la base ni au frontend ; aucun port publié. Le backend le joint par le
  réseau `downloads`, réservé à eux deux. C'est ce réseau qui tient lieu d'authentification.
- Au démarrage, le service efface les dossiers de travail (`.partiel-*`) laissés par un arrêt brutal : il
  doit donc être seul sur le volume.
- Un processus par tâche, tué avec sa descendance si le backend raccroche ou au bout d'une heure.
- Pour YouTube, Instagram et TikTok, seules leurs adresses sont acceptées, et seuls leurs extracteurs
  yt-dlp sont actifs : l'extracteur générique suivrait une redirection vers le réseau interne.
- Pour `web`, l'hôte est quelconque : `fetch.py` ne contacte que l'internet public. Le nom est résolu une
  fois, l'adresse IP obtenue est contrôlée, et c'est elle qui est contactée ; chaque redirection repasse par
  là, en http(s) seulement. Un nom inconnu et une adresse interdite donnent la même raison : elle ne dit
  rien du réseau interne.
- ffmpeg n'ouvre d'un fichier `web` que des formats vidéo listés, et que ce fichier : une liste de lecture
  déguisée en `.mp4` ne lui fait rien lire d'autre.
- Les cookies arrivent dans le corps de la demande, passent par un fichier 0600 effacé en fin de
  tâche, et n'apparaissent ni dans les journaux ni dans les refus.

## Contrat

### `POST /tasks`

```json
{
  "task_id": "uuid du scraping_job",
  "platform": "youtube | instagram | tiktok | web",
  "command": "discover | download",
  "url": "https://...",
  "item_id": "identifiant de la vidéo (download)",
  "prefix": "{tenant_id}/v2/{source_id}/ (download)",
  "cookies_b64": "cookies.txt en base64, facultatif"
}
```

Un champ inconnu ou invalide donne un `422`, sans recopie de la saisie.

Réponse `200`, `application/x-ndjson`, un événement par ligne :

```json
{"type": "started", "task_id": "..."}
{"type": "progress", "item_id": "...", "phase": "running"}
{"type": "found", "items": [{"id": "...", "url": "..."}]}
{"type": "discovered", "total": 2, "items": [{"id": "...", "url": "...", "title": "...", "duration_s": 812, "published_at": "...", "thumbnail_url": "...", "creator": "clea_ux", "caption": "..."}]}
{"type": "item_done", "item_id": "...", "audio_path": "...", "metadata": {"size_bytes": 14523412, "format": "mp3"}, "details": {"caption": "...", "published_at": "...", "creator": "..."}}
{"type": "item_failed", "item_id": "...", "error": "cette vidéo n'a pas de son"}
{"type": "error", "error": "..."}
{"type": "_exit", "returncode": 0}
```

- `progress` est un signe de vie, toutes les 20 s. Au bout de 60 s de silence, le backend tient la
  tâche pour morte.
- `found` annonce des vidéos pendant la recherche, par lots, toutes les 2 s au plus. Ce n'est qu'un
  aperçu : `discovered` les redonne toutes et clôt seul la recherche.
- `details` accompagne `item_done` et `item_failed` quand la page de la vidéo a pu être lue : légende
  complète, date exacte et compte auteur, que la liste d'une chaîne ne donne pas toujours.
  Pour `web` : titre inscrit dans le fichier, et durée du son obtenu.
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
- Chaque chaîne a son rythme, 1 vidéo toutes les 5 minutes par défaut (`sources.rate_limit_*`,
  migration 0022), appliqué à la prise du job. Un lien d'une seule vidéo n'est jamais freiné.
- `services/download_request.py` construit la demande. L'adresse de chaque vidéo est conservée à la
  découverte (`source_items.url`, migration 0018).
- `services/downloader_client.py` lit le flux.
- Une panne n'est pas un échec. Téléchargeur injoignable : la tâche retourne en attente et l'essai ne
  compte pas. Tâche interrompue en route : elle retourne en attente, et échoue à la troisième
  interruption. Dans les deux cas la file s'arrête 15 s. Disque plein ou volume absent : rien n'est
  pris tant que cela dure (`orchestrator.disk_space_low` ou
  `orchestrator.disk_guard_unavailable` dans les journaux).
- Un échec porte sa raison : sur la vidéo (`source_items.error`), ou dans `error` de
  `roles__request_status` si c'est la découverte qui échoue.

## Comptes

**Facultatifs.** Sans compte, le téléchargement se fait en anonyme. Avec un compte, ses cookies sont
utilisés ; ils servent aux vidéos qui demandent d'être connecté. L'utilisateur dépose son
`cookies.txt` dans « Ajouter un compte ».

Pas de connexion par OAuth : yt-dlp ne la prend plus en charge pour YouTube.

## Mise à jour de yt-dlp

Le service se met à jour seul, chaque lundi à 4 h UTC (`downloader/updater.py`) :

1. il installe la dernière version publiée **à côté** de celle qui tourne, et gallery-dl avec elle ;
2. il télécharge avec elle une vraie vidéo par plateforme ;
3. il l'adopte si les trois passent ; sinon il l'efface et garde la version en place.

- La toute première tentative a lieu deux minutes après le premier démarrage. Un lundi manqué,
  conteneur arrêté par exemple, est rattrapé au démarrage suivant.
- La version adoptée vit dans le volume `yt_dlp` (`YT_DLP_DIR`) et survit au redéploiement. Celle de
  l'image, figée dans `docker/downloader/uv.lock`, reprend la main si elle est plus récente ou si
  la version adoptée ne démarre plus.
- La version utilisée est donc celle de `GET /health`, pas forcément celle du dépôt.
- Dans le journal du service : `yt_dlp.updated`, `yt_dlp.up_to_date`, ou `yt_dlp.update_failed` avec
  la raison et la version gardée. Personne n'est prévenu autrement.

gallery-dl suit yt-dlp sans être essayé : lister un compte Instagram demande des cookies, que le
service ne garde pas.

L'essai seul se lance à la main dans le conteneur : `python -m downloader.check`. Il n'a pas lieu sur
GitHub, dont YouTube bloque les machines.
