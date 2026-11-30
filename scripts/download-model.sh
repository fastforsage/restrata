#!/usr/bin/env bash
# =============================================================================
# scripts/download-model.sh — докачиваемая загрузка и проверка GGUF-моделей
# для restrata-gfx906 (MI50 16 ГБ + 32 ГБ RAM).
#
# Примеры:
#   ./scripts/download-model.sh                      # Ornith-1.5 APEX-MTP-I-Quality (23.7 ГБ, по умолчанию)
#   ./scripts/download-model.sh --preset nail        # Nail-Qwen3.6-35B-A3B-MTP UD-Q4_K_XL (22.9 ГБ)
#   ./scripts/download-model.sh --preset kat         # KAT-Coder-V2.5-Dev APEX-MTP-I-Balanced (26.2 ГБ)
#   ./scripts/download-model.sh --preset tiel        # Tiel-Coder-35B-A3B-MTP UD-Q4_K_XL (22.7 ГБ)
#   ./scripts/download-model.sh --preset ornith-compact # Ornith-1.5 APEX-MTP-I-Compact (17.4 ГБ)
#   ./scripts/download-model.sh --repo ORG/REPO --file MODEL.gguf
#   HF_ENDPOINT=https://hf-mirror.com ./scripts/download-model.sh
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${REPO_ROOT}/.env"

PRESET="ornith"
CUSTOM_REPO=""
CUSTOM_FILE=""
MODELS_DIR_ARG=""
SKIP_SHA256="0"
UPDATE_ENV="1"

usage() {
  cat <<'EOF'
Использование: ./scripts/download-model.sh [опции]

Пресеты (--preset):
  ornith          Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf (23.7 ГБ, 4-6 bit + MTP, по умолчанию)
  nail            Nail-Qwen3.6-35B-A3B-MTP-UD-Q4_K_XL.gguf   (22.9 ГБ, родной Qwen3.6 + фикс шаблона)
  kat             Kwaipilot_KAT-Coder-V2.5-Dev-APEX-MTP-I-Balanced.gguf (26.2 ГБ, RL-агент + MTP)
  tiel            Tiel-Coder-35B-A3B-MTP-UD-Q4_K_XL.gguf     (22.7 ГБ, Sharp-шаблон + MTP)
  ornith-compact  Ornith-1.5-35B-A3B-APEX-MTP-I-Compact.gguf (17.4 ГБ, экономный по RAM)

Опции:
  --preset <имя>       Выбрать один из пресетов выше (по умолчанию: ornith)
  --repo <org/repo>    Произвольный репозиторий на Hugging Face
  --file <имя.gguf>    Имя .gguf файла в репозитории
  --dir <путь>         Папка для сохранения (по умолчанию MODELS_DIR из .env или ~/strata/gguf)
  --skip-sha256        Не считать SHA-256 после скачивания (быстрый старт)
  --no-update-env      Не обновлять STRATA_MODEL в .env
  -h, --help           Показать эту справку

Переменные окружения:
  HF_ENDPOINT          Зеркало Hugging Face (например https://hf-mirror.com при низкой скорости)
  HF_TOKEN             Токен Hugging Face (для закрытых репозиториев, не нужен для публичных)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --preset)
      PRESET="${2:-}"
      shift 2
      ;;
    --repo)
      CUSTOM_REPO="${2:-}"
      shift 2
      ;;
    --file)
      CUSTOM_FILE="${2:-}"
      shift 2
      ;;
    --dir)
      MODELS_DIR_ARG="${2:-}"
      shift 2
      ;;
    --skip-sha256)
      SKIP_SHA256="1"
      shift
      ;;
    --no-update-env)
      UPDATE_ENV="0"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[download-model] Неизвестный аргумент: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

read_env_var() {
  local key="$1"
  local file="$2"
  if [[ -f "${file}" ]]; then
    awk -F= -v k="${key}" '
      $0 !~ /^[[:space:]]*#/ && $1 == k {
        sub(/^[^=]*=/, "", $0)
        gsub(/^[[:space:]]*["'\'']?|["'\'']?[[:space:]]*$/, "", $0)
        print $0
        exit
      }
    ' "${file}"
  fi
}

expand_tilde() {
  local p="$1"
  if [[ "${p}" == "~" ]]; then
    printf '%s\n' "${HOME}"
  elif [[ "${p}" == "~/"* ]]; then
    printf '%s/%s\n' "${HOME}" "${p#~/}"
  else
    printf '%s\n' "${p}"
  fi
}

MODELS_DIR="${MODELS_DIR_ARG:-$(read_env_var MODELS_DIR "${ENV_FILE}")}"
MODELS_DIR="$(expand_tilde "${MODELS_DIR:-${HOME}/strata/gguf}")"

EXPECTED_BYTES=""
EXPECTED_SHA256=""
MIN_DISK_GB=26

if [[ -n "${CUSTOM_REPO}" || -n "${CUSTOM_FILE}" ]]; then
  if [[ -z "${CUSTOM_REPO}" || -z "${CUSTOM_FILE}" ]]; then
    echo "[download-model] Ошибка: укажите оба параметра --repo и --file." >&2
    exit 2
  fi
  HF_REPO="${CUSTOM_REPO}"
  GGUF_FILE="${CUSTOM_FILE}"
  MIN_DISK_GB=20
else
  case "${PRESET}" in
    ornith|ornith-quality)
      HF_REPO="mudler/Ornith-1.5-35B-A3B-APEX-MTP-GGUF"
      GGUF_FILE="Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf"
      EXPECTED_BYTES="23718411808"
      EXPECTED_SHA256="2cedb760ebafb9f4943b4eac92628306110fc04eeea45dae2e1396aad626e691"
      MIN_DISK_GB=25
      ;;
    ornith-compact)
      HF_REPO="mudler/Ornith-1.5-35B-A3B-APEX-MTP-GGUF"
      GGUF_FILE="Ornith-1.5-35B-A3B-APEX-MTP-I-Compact.gguf"
      EXPECTED_BYTES="17437861408"
      EXPECTED_SHA256="67e6cdff678e67180d3cd4eef55277277563319057de287b8855c4d1fbff4165"
      MIN_DISK_GB=19
      ;;
    nail)
      HF_REPO="peculiar-ragdoll/Nail-Qwen3.6-35B-A3B-GGUF-MTP"
      GGUF_FILE="Nail-Qwen3.6-35B-A3B-MTP-UD-Q4_K_XL.gguf"
      MIN_DISK_GB=25
      ;;
    kat)
      HF_REPO="gbuzhf/KAT-Coder-V2.5-Dev-APEX-MTP-GGUF"
      GGUF_FILE="Kwaipilot_KAT-Coder-V2.5-Dev-APEX-MTP-I-Balanced.gguf"
      MIN_DISK_GB=28
      ;;
    tiel)
      HF_REPO="peculiar-ragdoll/Tiel-Coder-35B-A3B-GGUF-MTP"
      GGUF_FILE="Tiel-Coder-35B-A3B-MTP-UD-Q4_K_XL.gguf"
      EXPECTED_BYTES="22749880160"
      EXPECTED_SHA256="54f46c4ce544c225122b0f066c2336f10404be7bc53b0cc94d1dbbc5e826bdc1"
      MIN_DISK_GB=25
      ;;
    *)
      echo "[download-model] Неизвестный пресет '${PRESET}'. Доступны: ornith, nail, kat, tiel, ornith-compact." >&2
      exit 2
      ;;
  esac
fi

mkdir -p "${MODELS_DIR}"
TARGET_PATH="${MODELS_DIR}/${GGUF_FILE}"
PART_PATH="${TARGET_PATH}.part"
HF_BASE="${HF_ENDPOINT:-https://huggingface.co}"
HF_BASE="${HF_BASE%/}"
DIRECT_URL="${HF_BASE}/${HF_REPO}/resolve/main/${GGUF_FILE}?download=true"

echo "=================================================================="
echo " Загрузка модели для restrata-gfx906"
echo " Репозиторий : ${HF_REPO}"
echo " Файл        : ${GGUF_FILE}"
echo " Папка       : ${MODELS_DIR}"
echo " Источник    : ${HF_BASE}"
echo "=================================================================="

verify_file() {
  local f="$1"
  if [[ ! -f "${f}" ]]; then
    return 1
  fi
  local actual_bytes
  actual_bytes="$(stat -c '%s' "${f}")"
  if [[ -n "${EXPECTED_BYTES}" && "${actual_bytes}" != "${EXPECTED_BYTES}" ]]; then
    echo "[download-model] Размер файла (${actual_bytes} байт) не совпадает с ожидаемым (${EXPECTED_BYTES} байт)." >&2
    return 1
  fi
  # Проверка магических байт заголовка GGUF ("GGUF")
  local magic
  magic="$(head -c 4 "${f}" || true)"
  if [[ "${magic}" != "GGUF" ]]; then
    echo "[download-model] Ошибка: файл ${f} не начинается с сигнатуры 'GGUF' (возможно HTML-ошибка или обрыв)." >&2
    return 1
  fi
  if [[ "${SKIP_SHA256}" != "1" && -n "${EXPECTED_SHA256}" ]] && command -v sha256sum >/dev/null 2>&1; then
    echo "[download-model] Проверка контрольной суммы SHA-256 (файл ~23 ГБ, подождите 20-60 сек)..."
    local got_sha
    got_sha="$(sha256sum "${f}" | awk '{print $1}')"
    if [[ "${got_sha}" != "${EXPECTED_SHA256}" ]]; then
      echo "[download-model] ОШИБКА SHA-256: получено ${got_sha}, ожидалось ${EXPECTED_SHA256}" >&2
      return 1
    fi
    echo "[download-model] SHA-256 совпал: ${got_sha}"
  fi
  return 0
}

if [[ -f "${TARGET_PATH}" ]]; then
  echo "[download-model] Файл уже существует, проверяем целостность..."
  if verify_file "${TARGET_PATH}"; then
    echo "[download-model] Модель уже скачана и проверена: ${TARGET_PATH}"
  else
    echo "[download-model] Существующий файл неполный или повреждён — переводим в докачку (${PART_PATH})."
    mv -f "${TARGET_PATH}" "${PART_PATH}"
  fi
fi

if [[ ! -f "${TARGET_PATH}" ]]; then
  FREE_KB="$(df -Pk "${MODELS_DIR}" | awk 'NR==2 {print $4}')"
  FREE_GB=$(( FREE_KB / 1024 / 1024 ))
  ALREADY_GB=0
  if [[ -f "${PART_PATH}" ]]; then
    ALREADY_GB=$(( $(stat -c '%s' "${PART_PATH}") / 1024 / 1024 / 1024 ))
  fi
  NEED_GB=$(( MIN_DISK_GB - ALREADY_GB ))
  if (( NEED_GB > 0 && FREE_GB < NEED_GB )); then
    echo "[download-model] Недостаточно места в ${MODELS_DIR}: свободно ${FREE_GB} ГБ, нужно минимум ~${NEED_GB} ГБ." >&2
    echo "[download-model] Укажите другой диск через --dir /путь/к/папке или MODELS_DIR в .env." >&2
    exit 1
  fi

  DOWNLOADED="0"
  if command -v hf >/dev/null 2>&1 && [[ ! -f "${PART_PATH}" ]]; then
    echo "[download-model] Скачивание через 'hf download'..."
    if HF_ENDPOINT="${HF_BASE}" hf download "${HF_REPO}" "${GGUF_FILE}" --local-dir "${MODELS_DIR}"; then
      DOWNLOADED="1"
    fi
  elif command -v huggingface-cli >/dev/null 2>&1 && [[ ! -f "${PART_PATH}" ]]; then
    echo "[download-model] Скачивание через 'huggingface-cli download'..."
    if HF_ENDPOINT="${HF_BASE}" huggingface-cli download "${HF_REPO}" "${GGUF_FILE}" --local-dir "${MODELS_DIR}"; then
      DOWNLOADED="1"
    fi
  fi

  if [[ "${DOWNLOADED}" != "1" ]]; then
    echo "[download-model] Прямая докачиваемая загрузка: ${DIRECT_URL}"
    AUTH_ARGS=()
    if [[ -n "${HF_TOKEN:-}" ]]; then
      AUTH_ARGS=(-H "Authorization: Bearer ${HF_TOKEN}")
    fi
    if command -v curl >/dev/null 2>&1; then
      curl -fL --retry 10 --retry-delay 5 --retry-all-errors -C - \
        "${AUTH_ARGS[@]}" \
        -o "${PART_PATH}" \
        "${DIRECT_URL}"
    elif command -v wget >/dev/null 2>&1; then
      if [[ -n "${HF_TOKEN:-}" ]]; then
        wget -c --tries=10 --header="Authorization: Bearer ${HF_TOKEN}" -O "${PART_PATH}" "${DIRECT_URL}"
      else
        wget -c --tries=10 -O "${PART_PATH}" "${DIRECT_URL}"
      fi
    else
      echo "[download-model] Ошибка: на хосте не найден ни curl, ни wget, ни hf." >&2
      exit 1
    fi
    mv -f "${PART_PATH}" "${TARGET_PATH}"
  fi

  verify_file "${TARGET_PATH}"
  echo "[download-model] Загрузка успешно завершена: ${TARGET_PATH}"
fi

if [[ "${UPDATE_ENV}" == "1" && -f "${ENV_FILE}" ]]; then
  if grep -qE '^STRATA_MODEL=' "${ENV_FILE}"; then
    sed -i "s|^STRATA_MODEL=.*|STRATA_MODEL=/models/${GGUF_FILE}|" "${ENV_FILE}"
  else
    printf '\nSTRATA_MODEL=/models/%s\n' "${GGUF_FILE}" >> "${ENV_FILE}"
  fi
  echo "[download-model] В ${ENV_FILE} прописано: STRATA_MODEL=/models/${GGUF_FILE}"
fi
