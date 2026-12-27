# CI / CD + Déploiement — pipeline complet

## Livrer

- **Komodo** (`roles-dev`) : pousser sur `dev`. `build-app` publie les images, puis Komodo redéploie.
- **Machine de test** : `sudo ./dev-deploy.sh dev` sur la machine (images construites sur place).

# CI / CD — Build et publication des images Docker (toutes sur GHCR)

## Vue d'ensemble

Workflows GitHub Actions :

- **`test.yml`** — déclenché sur push/PR. 3 jobs en parallèle : backend (pytest + ruff), téléchargeur (pytest + ruff), frontend (vitest + typecheck + lint). ~3-5 min.
- **`build-app.yml`** — déclenché sur push `main`, `dev` et tags `v*`. Build & push matriciel de 3 images applicatives sur GHCR : `backend-roles`, `frontend-roles` et `downloader-roles`. ~3-5 min.

**Mise à jour hebdomadaire de yt-dlp** : elle ne passe pas par GitHub, dont YouTube bloque les machines (« Sign in to confirm you're not a bot », mesuré le 2026-12-23). Le service `downloader` s'en charge lui-même : `docs/specs/03-scrapers.md`.

**Directive** : toutes les images Docker sont buildées sur GitHub Actions, jamais en local. Aucun build sur la machine de dev Windows. Le `docker-compose.yml` pull depuis GHCR par défaut. Pour builder localement (sur LXC pve1 par exemple), copier `docker-compose.override.yml.example` vers `docker-compose.override.yml`.

## Images (3 au total)

| Image | Workflow | Base | Notes |
| --- | --- | --- | --- |
| `backend-roles` | `build-app.yml` | `python:3.12-slim` | FastAPI + asyncpg, healthcheck `/health/` |
| `frontend-roles` | `build-app.yml` | `node:20-alpine` | Next.js 14, multi-stage prod (`next start`) |
| `downloader-roles` | `build-app.yml` | `python:3.12-slim` | yt-dlp + ffmpeg + deno, healthcheck `/health` |

## Registry : GHCR (GitHub Container Registry)

Images publiées sous `ghcr.io/<owner>/<image>:<tag>`. Tags :

- `:sha-<short>` — un par commit
- `:latest` — dernier push `main`
- `:dev` — dernier push `dev` (images de `build-app.yml` seulement), stack Komodo `roles-dev` (`deploy/komodo/roles.toml`, Action `deploy-dev`)
- `:uat` — dernier push `main` (mêmes images), stack Komodo `roles-uat` (`deploy/komodo/roles-uat.toml`, Action `deploy-uat`)
- `:vX.Y.Z` — quand un tag `v*` est poussé

Les Actions `deploy-dev` et `deploy-uat` déploient aussi la stack et publient son adresse dans Cloudflare Manager (section `[stack.public]` du TOML). Prérequis, une fois : variable Komodo secrète `CLOUDFLARE_MANAGER_KEY` (droits Lire et Ajouter seulement) et champ External Address du serveur. `deploy-uat` livre `main` : la branche doit porter `roles-uat.toml` et `build-app` y avoir publié les images `:uat`.

Une fois les images publiées, `build-app` appelle le webhook de la stack correspondante. Secrets GitHub du dépôt : `KOMODO_URL`, `KOMODO_DEV_WEBHOOK_SECRET` et `KOMODO_UAT_WEBHOOK_SECRET` (valeurs de `ROLES_WEBHOOK_SECRET` et `ROLES_UAT_WEBHOOK_SECRET` dans Komodo). Sans eux, l'appel est sauté avec un avertissement.

Auth : chaque workflow utilise `${{ secrets.GITHUB_TOKEN }}` avec `permissions: packages: write`. Aucun PAT manuel requis pour la publication CI.

## Bootstrap GHCR (à faire une fois)

1. Vérifier que GHCR est activé sur le repo (Settings → Packages).
2. Au premier push sur `main`, le workflow `build-app` publie automatiquement les images.
3. Après la première publication, vérifier que les packages apparaissent dans la section "Packages" du repo GitHub. Par défaut, chaque package est privé.
4. Pour rendre un package public : Repo → Packages → cliquer sur l'image → "Package settings" → "Change visibility" → Public. Refaire pour chaque image qu'on souhaite consommer publiquement.

## Pull des images depuis docker-compose

Configurer `.env` à partir de `.env.example` :

```bash
GHCR_OWNER=<github-username-lowercase>
IMAGE_TAG=latest                 # ou sha-XXX, vX.Y.Z
```

`IMAGE_TAG` est commun à toutes les images Role Builder (backend, frontend, downloader).

Si l'image est privée :

```bash
echo "$GHCR_PAT" | docker login ghcr.io -u <github-username> --password-stdin
```

`GHCR_PAT` = Personal Access Token (classic) avec scope `read:packages`. Pour les images publiques, le login est facultatif.

Puis :

```bash
docker compose pull
docker compose up -d
```

## Forcer un rebuild / retag

Chaque workflow déclare `workflow_dispatch: {}`, ce qui permet un déclenchement manuel depuis l'onglet Actions du repo (bouton "Run workflow"). Utile pour repush un tag identique après une correction d'infra (par exemple repackager `:latest` à partir d'un commit non encore poussé sur `main`).

## Build local (override optionnel)

Cas d'usage : LXC pve1 sans accès GHCR, ou dev qui veut un cycle build-test rapide.

1. `cp docker-compose.override.yml.example docker-compose.override.yml`
2. Ajuster les volumes / chemins si nécessaire.
3. `docker compose up -d --build` — Compose merge l'override avec le compose principal et build au lieu de pull.

Le tag local de l'image suit le nom GHCR (`ghcr.io/...`) mais n'est pas pushé.

## Provisioning d'une machine de test (LXC Proxmox)

Deux scripts dans `infra/` pour provisionner une machine de test "from scratch" :

### `infra/00-create-lxc.sh` — Crée le LXC Docker-ready

À exécuter **sur l'hôte Proxmox**. Crée un container LXC privileged avec :
- AppArmor unconfined, nesting + keyctl, cgroup2 all (pré-requis Docker dans LXC)
- Réseau DHCP via `systemd-networkd`
- SSH ed25519 (clé root + clé dédiée user `agflow` avec sudo NOPASSWD)
- Appel automatique de `01-install-docker.sh` à la fin

```bash
# Pré-requis : un template Ubuntu sur le storage local
pveam update
pveam download local ubuntu-24.04-standard_24.04-2_amd64.tar.zst

# Créer le LXC
ssh pve "/root/infra/00-create-lxc.sh 200 agflow-rolebuilder-test"
# Output JSON : {"status":"ok","ctid":"200","ip":"...","user":"agflow","password":"...","ssh_key":"..."}
```

Le script est **idempotent** : si le LXC existe déjà, il reconfigure (avec backup `.conf`).

### `infra/01-install-docker.sh` — Installe Docker dans le LXC

Appelé automatiquement par `00`. Installe :
- Docker Engine + Compose plugin + Buildx (depuis le repo Docker officiel)
- Caddy (reverse proxy HTTP-only — SSL géré par Cloudflare Tunnel en front)
- Configuration `/etc/docker/daemon.json` : log rotation, address pool 172.20.0.0/16, overlay2, live-restore

À la fin, `docker run hello-world` est testé.

### Optionnel : `infra/02-install-alloy.sh` — Collecteur logs

Installe **Grafana Alloy** (récolte les logs Docker + journald → Loki). Hors-scope MVP. À déployer en bulk sur tous les LXC actifs via `infra/deploy-alloy-all.sh`. Cf. spec observabilité (héritée d'agflow.docker).

---

## Logs et debugging

- Voir l'onglet "Actions" du repo GitHub.
- Logs persistés 90 jours par défaut.
- Si un build échoue, regarder le step "Build & push" pour le contexte Docker (chemin du Dockerfile, dépendance manquante, etc.).
- Tous les workflows utilisent `docker/setup-buildx-action@v3` + `docker/build-push-action@v6` (cache layer, multi-arch possible).
