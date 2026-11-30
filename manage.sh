#!/usr/bin/env bash
# =============================================================================
# manage.sh — управление контейнером restrata, проверка VRAM/RAM (VmLck),
# тест скорости генерации, проверка отсутствия чтений с диска и смена модели.
# =============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="${REPO_ROOT}/docker-compose.run.yml"
ENV_FILE="${REPO_ROOT}/.env"

compose_cmd() {
  if [[ -f "${ENV_FILE}" ]]; then
    docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" "$@"
  else
    docker compose -f "${COMPOSE_FILE}" "$@"
  fi
}

read_env_var() {
  local key="$1"
  if [[ -f "${ENV_FILE}" ]]; then
    awk -F= -v k="${key}" '
      $0 !~ /^[[:space:]]*#/ && $1 == k {
        sub(/^[^=]*=/, "", $0)
        gsub(/^[[:space:]]*["'\'']?|["'\'']?[[:space:]]*$/, "", $0)
        print $0
        exit
      }
    ' "${ENV_FILE}"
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

PORT="$(read_env_var STRATA_PORT)"
PORT="${PORT:-8085}"
API_TOKEN="$(read_env_var STRATA_API_TOKEN)"
MODELS_DIR="$(expand_tilde "$(read_env_var MODELS_DIR)")"
MODELS_DIR="${MODELS_DIR:-${HOME}/strata/gguf}"

show_gpu_and_ram() {
  echo "=== Память AMD GPU (sysfs) ==="
  local found=0
  for d in /sys/class/drm/card*/device; do
    if [[ -f "${d}/mem_info_vram_used" && -f "${d}/mem_info_vram_total" ]]; then
      found=1
      local card used total used_gib total_gib temp_str=""
      card="$(basename "$(dirname "${d}")")"
      used="$(cat "${d}/mem_info_vram_used" 2>/dev/null || echo 0)"
      total="$(cat "${d}/mem_info_vram_total" 2>/dev/null || echo 0)"
      used_gib="$(awk -v b="${used}" 'BEGIN {printf "%.2f", b/1073741824}')"
      total_gib="$(awk -v b="${total}" 'BEGIN {printf "%.2f", b/1073741824}')"
      for t in "${d}"/hwmon/hwmon*/temp1_input; do
        if [[ -f "${t}" ]]; then
          temp_str=", температура $(awk -v m="$(cat "${t}")" 'BEGIN {printf "%.0f°C", m/1000}')"
          break
        fi
      done
      echo "  ${card}: VRAM ${used_gib} / ${total_gib} GiB${temp_str}"
    fi
  done
  [[ "${found}" == "0" ]] && echo "  AMD sysfs счётчики VRAM не найдены на этом хосте."

  echo "=== Процесс strata-poly и залоченные эксперты в RAM (VmLck) ==="
  if docker inspect -f '{{.State.Running}}' restrata 2>/dev/null | grep -q true; then
    docker exec restrata /bin/bash -lc '
      pid="$(pgrep -f "strata-poly" | head -n 1 || true)"
      if [ -z "${pid}" ]; then
        echo "  strata-poly ещё не запущен (сервер в процессе старта или выгружен)."
      else
        awk "/^(Name|VmRSS|VmLck|Threads):/ {printf \"  %-10s %s %s\n\", \$1, \$2, \$3}" "/proc/${pid}/status"
      fi
    '
  else
    echo "  Контейнер restrata остановлен."
  fi
}

cmd_status() {
  echo "=== Контейнер restrata ==="
  compose_cmd ps
  echo
  echo "=== Healthcheck (http://127.0.0.1:${PORT}/health) ==="
  if curl -fsS "http://127.0.0.1:${PORT}/health"; then
    echo
  else
    echo "  Сервер пока не отвечает на порту ${PORT} (проверьте: ./manage.sh logs)"
  fi
  echo
  show_gpu_and_ram
}

run_inference_probe() {
  local auth_args=()
  if [[ -n "${API_TOKEN}" ]]; then
    auth_args=(-H "Authorization: Bearer ${API_TOKEN}")
  fi
  local t0 t1 resp
  t0="$(date +%s%3N)"
  resp="$(curl -fsS -X POST "http://127.0.0.1:${PORT}/v1/chat/completions" \
    -H "Content-Type: application/json" \
    "${auth_args[@]}" \
    -d '{
      "messages": [
        {"role": "system", "content": "Отвечай кратко на русском языке."},
        {"role": "user", "content": "Напиши на Python короткую функцию бинарного поиска с аннотациями типов и одной строкой пояснения."}
      ],
      "temperature": 0.6,
      "max_tokens": 220
    }')"
  t1="$(date +%s%3N)"
  python3 - "${resp}" "$(( t1 - t0 ))" <<'PY'
import json, sys
data = json.loads(sys.argv[1])
elapsed_s = max(float(sys.argv[2]) / 1000.0, 0.001)
msg = data["choices"][0]["message"]
content = msg.get("content") or ""
usage = data.get("usage") or {}
comp_toks = int(usage.get("completion_tokens") or 0)
tps = comp_toks / elapsed_s if comp_toks else 0.0
print("--- Ответ модели ---")
print(content.strip())
print("--------------------")
print(f"Время запроса: {elapsed_s:.2f} с | Сгенерировано токенов: {comp_toks} | Эффективная скорость: {tps:.1f} ток/с")
PY
}

cmd_test() {
  echo "[manage] Отправка тестового запроса на русский кодинг (http://127.0.0.1:${PORT}/v1/chat/completions)..."
  run_inference_probe
}

read_blk_bytes() {
  # Считывает суммарные прочитанные сектора блочных устройств (кроме loop/ram) в байтах
  awk '$3 !~ /^(loop|ram|sr|dm-)/ {sum += $6 * 512} END {printf "%.0f", sum+0}' /proc/diskstats
}

cmd_disk_check() {
  echo "=== Проверка работы строго из VRAM + RAM (0 чтений весов с диска) ==="
  show_gpu_and_ram
  echo
  echo "[manage] Замер дискового чтения хоста ДО и ПОСЛЕ генерации ответа..."
  local b0 b1 delta_kb
  b0="$(read_blk_bytes)"
  run_inference_probe
  b1="$(read_blk_bytes)"
  delta_kb=$(( (b1 - b0) / 1024 ))
  echo
  echo "=== Итог замера диска за время генерации: прочитано ${delta_kb} КиБ ==="
  if (( delta_kb < 1024 )); then
    echo "ОТЛИЧНО: веса модели НЕ читаются с диска (100% работают из VRAM + залоченной RAM)!"
  else
    echo "ВНИМАНИЕ: зафиксировано чтение ${delta_kb} КиБ с диска. Убедитесь, что в .env включён STRATA_EXTRA_ARGS=--lock-experts и хватает свободной RAM."
  fi
}

cmd_models() {
  local current
  current="$(read_env_var STRATA_MODEL)"
  echo "Папка моделей на хосте: ${MODELS_DIR}"
  echo "Активный STRATA_MODEL : ${current:-<автовыбор первого .gguf>}"
  echo "--- Найденные .gguf файлы ---"
  if [[ -d "${MODELS_DIR}" ]]; then
    ls -lh "${MODELS_DIR}"/*.gguf 2>/dev/null || echo "  (в папке пока нет .gguf файлов)"
  else
    echo "  (папка ${MODELS_DIR} ещё не создана)"
  fi
}

cmd_switch() {
  local target="${1:-}"
  if [[ -z "${target}" ]]; then
    echo "Использование: ./manage.sh switch <ornith|nail|kat|tiel|ornith-compact|ИмяФайла.gguf>" >&2
    exit 2
  fi
  if [[ ! -f "${ENV_FILE}" && -f "${REPO_ROOT}/.env.example" ]]; then
    cp "${REPO_ROOT}/.env.example" "${ENV_FILE}"
  fi
  case "${target}" in
    ornith|ornith-quality|ornith-compact|nail|kat|tiel)
      "${REPO_ROOT}/scripts/download-model.sh" --preset "${target}"
      ;;
    *.gguf)
      local base
      base="$(basename "${target}")"
      if [[ ! -f "${MODELS_DIR}/${base}" ]]; then
        echo "[manage] Файл ${MODELS_DIR}/${base} не найден." >&2
        exit 1
      fi
      if grep -qE '^STRATA_MODEL=' "${ENV_FILE}"; then
        sed -i "s|^STRATA_MODEL=.*|STRATA_MODEL=/models/${base}|" "${ENV_FILE}"
      else
        printf '\nSTRATA_MODEL=/models/%s\n' "${base}" >> "${ENV_FILE}"
      fi
      echo "[manage] В .env установлена модель: /models/${base}"
      ;;
    *)
      echo "[manage] Неизвестный пресет или имя файла: ${target}" >&2
      exit 2
      ;;
  esac
  echo "[manage] Перезапуск контейнера restrata с новой моделью..."
  compose_cmd up -d --force-recreate
  echo "[manage] Готово! Следить за загрузкой: ./manage.sh logs"
}

usage() {
  cat <<'EOF'
Использование: ./manage.sh <команда>

Команды:
  status                 Статус контейнера, /health, загрузка VRAM карты и VmLck в RAM
  start                  Запустить контейнер (docker compose up -d)
  stop                   Корректно остановить контейнер (с сохранением expert-profile.txt)
  restart                Перезапустить контейнер с перечитыванием .env
  pull                   Обновить образ fastforsage/restrata-gfx906:latest из Docker Hub
  logs                   Поток логов сервера и движка (Ctrl+C для выхода)
  test                   Отправить проверочный запрос на генерацию кода на русском и замерить ток/с
  disk-check             Проверить VmLck и убедиться, что за время генерации с SSD читается 0 байт
  models                 Показать скачанные .gguf в папке моделей и текущую активную модель
  switch <пресет|файл>   Скачать/переключить модель (ornith, nail, kat, tiel или Имя.gguf) и перезапустить
EOF
}

ACTION="${1:-status}"
shift || true

case "${ACTION}" in
  status)     cmd_status ;;
  start)      compose_cmd up -d && cmd_status ;;
  stop)       compose_cmd stop ;;
  restart)    compose_cmd up -d --force-recreate ;;
  pull)       compose_cmd pull ;;
  logs)       compose_cmd logs -f --tail=100 ;;
  test)       cmd_test ;;
  disk-check) cmd_disk_check ;;
  models)     cmd_models ;;
  switch)     cmd_switch "${1:-}" ;;
  -h|--help|help) usage ;;
  *)
    echo "[manage] Неизвестная команда: ${ACTION}" >&2
    usage >&2
    exit 2
    ;;
esac
