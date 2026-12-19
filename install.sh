#!/usr/bin/env bash
# =============================================================================
# install.sh — автоматическая установка "под ключ" restrata-gfx906 на хост
# с AMD Instinct MI50 (16 ГБ) + 32 ГБ RAM и Btrfs subvolume /home/admin/models.
#
# Что делает скрипт:
#   1) Проверяет устройства ROCm (/dev/kfd, /dev/dri), Docker, ОЗУ и ФС Btrfs.
#   2) Включает на /home/admin/models (или ~/models) защиту от сжатия и CoW:
#      chattr +C (NODATACOW — работает даже при compress-force!) + compression=none,
#      и размещает .strata/{data,configs,.tmp} внутри того же несжатого subvolume.
#   3) Скачивает напрямую (без кэша в ~/.cache) модель Ornith-1.5 APEX-MTP-I-Quality.
#   4) Скачивает готовый образ fastforsage/restrata-gfx906:latest и поднимает сервис.
#   5) Дожидается готовности /health (loaded: true) и проверяет VRAM / VmLck / Btrfs.
# =============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="${REPO_ROOT}/docker-compose.run.yml"
ENV_FILE="${REPO_ROOT}/.env"

# shellcheck source=scripts/btrfs-helper.sh
source "${REPO_ROOT}/scripts/btrfs-helper.sh"

PRESET="ornith"
MODELS_DIR_OVERRIDE=""
PORT_OVERRIDE=""
SKIP_SHA256="0"
SKIP_TEST="0"

usage() {
  cat <<'EOF'
Использование: ./install.sh [опции]

Опции:
  --preset <ornith|nail|kat|tiel|ornith-compact|qwopus|qwen35|qwen4|inkling|pplx>  Какую модель поставить (по умолчанию: ornith)
  --models-dir <путь>    Папка/subvolume для весов и данных (по умолчанию: /home/admin/models или ~/models)
  --port <порт>          HTTP-порт API и Web UI (по умолчанию: 8085)
  --skip-sha256          Пропустить проверку SHA-256 после скачивания модели
  --skip-test            Не ждать полной загрузки модели в VRAM/RAM после запуска контейнера
  -h, --help             Показать справку

Подсказка при медленной загрузке с Hugging Face:
  HF_ENDPOINT=https://hf-mirror.com ./install.sh
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --preset)      PRESET="${2:-}"; shift 2 ;;
    --models-dir|--base-dir) MODELS_DIR_OVERRIDE="${2:-}"; shift 2 ;;
    --port)        PORT_OVERRIDE="${2:-}"; shift 2 ;;
    --skip-sha256) SKIP_SHA256="1"; shift ;;
    --skip-test)   SKIP_TEST="1"; shift ;;
    -h|--help)     usage; exit 0 ;;
    *)
      echo "[install] Неизвестный аргумент: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

echo "=================================================================="
echo " Установка restrata-gfx906 (MI50 16 ГБ + 32 ГБ RAM, Btrfs NOCOW)"
echo "=================================================================="

echo
echo "[Шаг 1/5] Проверка окружения хоста (ROCm/KFD, Docker, ОЗУ)..."

if [[ ! -e /dev/kfd || ! -d /dev/dri ]]; then
  echo "[install] ОШИБКА: не найдены /dev/kfd или /dev/dri." >&2
  echo "          Убедитесь, что загружен драйвер ядра amdgpu (lsmod | grep amdgpu)." >&2
  exit 1
fi
echo "  [OK] Устройства GPU найдены (/dev/kfd, /dev/dri)."

if ! command -v docker >/dev/null 2>&1; then
  echo "[install] ОШИБКА: не установлен Docker (https://docs.docker.com/engine/install/)." >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "[install] ОШИБКА: нет доступа к демону Docker." >&2
  echo "          Добавьте пользователя в группу docker: sudo usermod -aG docker \$USER && newgrp docker" >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "[install] ОШИБКА: не найден плагин 'docker compose' (Docker Compose v2)." >&2
  exit 1
fi
echo "  [OK] Docker и Docker Compose v2 работают."

TOTAL_RAM_GB="$(awk '/MemTotal:/ {printf "%.0f", $2/1024/1024}' /proc/meminfo)"
AVAIL_RAM_GB="$(awk '/MemAvailable:/ {printf "%.0f", $2/1024/1024}' /proc/meminfo)"
echo "  [OK] Системная RAM: всего ~${TOTAL_RAM_GB} GiB, свободно сейчас ~${AVAIL_RAM_GB} GiB."
if (( AVAIL_RAM_GB < 13 )); then
  echo "  [!] ВНИМАНИЕ: сейчас свободно меньше 13 GiB RAM (${AVAIL_RAM_GB} GiB)."
  echo "      Для 23.7 ГБ модели с --lock-experts желательно освободить ~14-16 GiB ОЗУ перед стартом."
fi

echo
echo "[Шаг 2/5] Подготовка subvolume моделей (отключение сжатия Btrfs и CoW)..."
if [[ -n "${MODELS_DIR_OVERRIDE}" ]]; then
  MODELS_DIR="$(expand_tilde "${MODELS_DIR_OVERRIDE}")"
else
  MODELS_DIR="$(resolve_models_dir "${ENV_FILE}")"
fi
DATA_DIR="${MODELS_DIR}/.strata/data"
CONFIGS_DIR="${MODELS_DIR}/.strata/configs"

# Выставляем chattr +C (NODATACOW) + compression=none на корень subvolume и все рабочие подпапки,
# чтобы ни веса (.gguf), ни SQLite (conversations.db), ни временные файлы (.tmp) не сжимались!
prepare_uncompressed_dir "${MODELS_DIR}"
prepare_uncompressed_dir "${MODELS_DIR}/.strata"
prepare_uncompressed_dir "${DATA_DIR}"
prepare_uncompressed_dir "${CONFIGS_DIR}"
prepare_uncompressed_dir "${MODELS_DIR}/.tmp"

print_btrfs_diagnostics "${MODELS_DIR}" "${DATA_DIR}"

if [[ ! -f "${ENV_FILE}" ]]; then
  cp "${REPO_ROOT}/.env.example" "${ENV_FILE}"
  sed -i "s|^MODELS_DIR=.*|MODELS_DIR=${MODELS_DIR}|" "${ENV_FILE}"
  sed -i "s|^DATA_DIR=.*|DATA_DIR=${DATA_DIR}|" "${ENV_FILE}"
  sed -i "s|^CONFIGS_DIR=.*|CONFIGS_DIR=${CONFIGS_DIR}|" "${ENV_FILE}"
  echo "  [OK] Создан ${ENV_FILE} (MODELS_DIR=${MODELS_DIR})."
else
  echo "  [OK] Используем существующий ${ENV_FILE}."
fi

if [[ -n "${PORT_OVERRIDE}" ]]; then
  if grep -qE '^STRATA_PORT=' "${ENV_FILE}"; then
    sed -i "s|^STRATA_PORT=.*|STRATA_PORT=${PORT_OVERRIDE}|" "${ENV_FILE}"
  else
    printf '\nSTRATA_PORT=%s\n' "${PORT_OVERRIDE}" >> "${ENV_FILE}"
  fi
fi

echo
echo "[Шаг 3/5] Скачивание модели напрямую в ${MODELS_DIR} (пресет: ${PRESET})..."
DL_ARGS=(--preset "${PRESET}" --dir "${MODELS_DIR}")
[[ "${SKIP_SHA256}" == "1" ]] && DL_ARGS+=(--skip-sha256)
"${REPO_ROOT}/scripts/download-model.sh" "${DL_ARGS[@]}"

echo
echo "[Шаг 4/5] Загрузка образа fastforsage/restrata-gfx906:latest и запуск контейнера..."
docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" pull
docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" up -d

PORT="$(read_env_var STRATA_PORT "${ENV_FILE}")"
PORT="${PORT:-8085}"

if [[ "${SKIP_TEST}" == "1" ]]; then
  echo
  echo "Контейнер запущен! Проверить готовность: ./manage.sh logs"
  exit 0
fi

echo
echo "[Шаг 5/5] Ожидание извлечения токенизатора и загрузки модели в VRAM + RAM (обычно 1-3 мин)..."
READY="0"
for (( i = 1; i <= 90; i++ )); do
  if ! docker inspect -f '{{.State.Running}}' restrata 2>/dev/null | grep -q true; then
    echo
    echo "[install] ОШИБКА: контейнер restrata остановился. Последние строки лога:" >&2
    docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" logs --tail=60 >&2
    exit 1
  fi
  HEALTH_JSON="$(curl -fsS "http://127.0.0.1:${PORT}/health" 2>/dev/null || true)"
  if [[ -n "${HEALTH_JSON}" ]] && python3 -c 'import json,sys; sys.exit(0 if json.loads(sys.argv[1]).get("loaded") else 1)' "${HEALTH_JSON}" 2>/dev/null; then
    READY="1"
    break
  fi
  printf '.'
  sleep 4
done
echo

if [[ "${READY}" != "1" ]]; then
  echo "[install] Сервер ещё догружает веса (превышено ожидание 6 минут). Проверьте логи: ./manage.sh logs"
  exit 0
fi

echo "  [OK] Модель полностью загружена и готова к запросам!"
echo
"${REPO_ROOT}/manage.sh" status
echo
"${REPO_ROOT}/manage.sh" test || true

HOST_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
HOST_IP="${HOST_IP:-127.0.0.1}"

cat <<EOF

==================================================================
 УСТАНОВКА ЗАВЕРШЕНА!
==================================================================
 Web UI (чат)        : http://${HOST_IP}:${PORT}/
 Монитор запросов    : http://${HOST_IP}:${PORT}/api-monitor
 OpenAI Base URL     : http://${HOST_IP}:${PORT}/v1
 Anthropic Base URL  : http://${HOST_IP}:${PORT}

 Полезные команды:
   ./manage.sh status       — статус VRAM карты, VmLck в RAM и Btrfs (+C)
   ./manage.sh btrfs-check  — проверка отсутствия сжатия Btrfs на .gguf и SQLite
   ./manage.sh disk-check   — убедиться, что чтение с диска во время ответа = 0 КиБ
   ./manage.sh logs         — логи сервера в реальном времени
   ./manage.sh switch nail  — скачать и переключиться на другую модель

 Подробная настройка агентов (Roo Code / Cline / Kilo / Claude Code / OpenCode):
   см. файл INSTALL.md
==================================================================
EOF
