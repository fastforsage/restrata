#!/usr/bin/env bash
# Локальная сборка образа (если есть Docker + достаточно RAM/ядер, GPU не нужен).
# Либо используйте GitHub Actions (.github/workflows/build.yml) для сборки и пуша в Docker Hub.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE="${1:-restrata-gfx906:local}"
POLYSTRATA_REPO="${POLYSTRATA_REPO:-https://github.com/simplexai-labs/PolyStrata.git}"
POLYSTRATA_COMMIT="${POLYSTRATA_COMMIT:-42e489d145aaf4430b54f2c58679be27d45faf17}"

echo "== docker build -> ${IMAGE} (PolyStrata: ${POLYSTRATA_REPO} @ ${POLYSTRATA_COMMIT}) =="
DOCKER_BUILDKIT=1 docker build \
  --build-arg POLYSTRATA_REPO="${POLYSTRATA_REPO}" \
  --build-arg POLYSTRATA_COMMIT="${POLYSTRATA_COMMIT}" \
  -f "${SCRIPT_DIR}/Dockerfile" \
  -t "${IMAGE}" \
  "${SCRIPT_DIR}"

echo "== готово: ${IMAGE} =="
echo "Извлечь бинарь: docker create --name t ${IMAGE} && docker cp t:/usr/local/bin/restrata ./restrata && docker rm t"
