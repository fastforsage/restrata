#!/usr/bin/env bash
# Локальная сборка образа (если у тебя есть Docker + достаточно RAM/ядер, GPU не нужно).
# Или используй GitHub Actions (см. .github/workflows/build.yml) — он соберёт и запушит в Docker Hub.
set -euo pipefail

IMAGE="${1:-restrata-gfx906:local}"
CLONE_URL="${POLYSTRATA_REPO:-https://github.com/DonGlover/PolyStrata}"

if [ ! -d engine ]; then
  echo "== клонирую PolyStrata в ./PolyStrata =="
  rm -rf PolyStrata
  git clone --depth 1 "$CLONE_URL" PolyStrata
  cp gfx906-restrata.patch PolyStrata/ 2>/dev/null || true
  cp strata-tiel.json PolyStrata/ 2>/dev/null || true
  cd PolyStrata
fi

echo "== docker build -> $IMAGE =="
docker build -f ../Dockerfile -t "$IMAGE" .

echo "== готово: $IMAGE =="
echo "Извлечь бинарь: docker create --name t $IMAGE && docker cp t:/usr/local/bin/restrata ./restrata && docker rm t"
