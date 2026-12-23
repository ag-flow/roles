#!/usr/bin/env bash
set -euo pipefail

IMAGE_TAG="${IMAGE_TAG:-latest}"

# $1 = image, $2 = Dockerfile, $3 = contexte
build_image() {
  echo "Build $1:${IMAGE_TAG}"
  docker build -f "$2" -t "$1:${IMAGE_TAG}" "$3"
}

# Retire les autres tags de NOTRE image, jamais celles des autres projets.
remove_old_tags() {
  echo "Nettoyage des anciennes images $1..."
  docker images "$1" --format "{{.Repository}}:{{.Tag}} {{.ID}}" \
    | grep -v "^$1:${IMAGE_TAG} " \
    | awk '{print $2}' \
    | xargs -r docker rmi || true
}

build_image backend-roles backend/Dockerfile .
build_image frontend-roles frontend/Dockerfile frontend
build_image downloader-roles docker/downloader/Dockerfile docker/downloader

for image in backend-roles frontend-roles downloader-roles; do
  remove_old_tags "$image"
done

echo "Prune des layers Docker inutilisés..."
docker image prune -f

echo "Images restantes :"
docker images | grep -E "backend-roles|frontend-roles|downloader-roles"
