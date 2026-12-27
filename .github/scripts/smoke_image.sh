#!/usr/bin/env bash
# Démarre l'image `smoke` d'un service avec le compose de production, base
# comprise, et attend qu'elle réponde. Valeurs jetables, générées ici.
set -euo pipefail

service="$1"
export GHCR_OWNER=smoke IMAGE_TAG=smoke COMPOSE_PROJECT_NAME=smoke
export POSTGRES_PASSWORD NEXTAUTH_SECRET SECRET_ENCRYPTION_KEY LOCAL_ADMIN_SECRET EMAIL_HASH_KEY AUDIO_VOLUME_HOST_DIR
POSTGRES_PASSWORD=$(openssl rand -hex 24)
NEXTAUTH_SECRET=$(openssl rand -hex 32)
LOCAL_ADMIN_SECRET=$(openssl rand -hex 32)
EMAIL_HASH_KEY=$(openssl rand -hex 32)
SECRET_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
AUDIO_VOLUME_HOST_DIR=$(mktemp -d)
export NEXTAUTH_URL=http://localhost:3000

compose() { docker compose -f docker-compose.yml "$@"; }
finish() {
  status=$?
  [ "$status" -eq 0 ] || compose logs --tail 60
  compose down -v >/dev/null 2>&1 || true
  exit "$status"
}
trap finish EXIT

case "$service" in
  backend)
    compose up -d --wait --wait-timeout 150 backend
    curl -fsS http://localhost:8000/health/
    compose exec -T backend test -s /app/docs/contracts/roles-mcp.openapi.json
    # Base neuve : l'inscription du premier admin doit être proposée.
    curl -fsS http://localhost:8000/api/auth/bootstrap | grep -q '"required":true'
    ;;
  frontend)
    # Sans le backend : son image se construit en parallèle, dans un autre job.
    compose up -d --no-deps frontend
    curl -fsSL -o /dev/null --retry 20 --retry-delay 2 --retry-all-errors http://localhost:3000/login
    ;;
  downloader)
    # `--wait` attend /health, donc un volume audio accessible en écriture.
    compose up -d --no-deps --wait --wait-timeout 60 downloader
    ;;
  *)
    echo "service inconnu : $service" >&2
    exit 2
    ;;
esac
echo "$service : démarre et répond"
