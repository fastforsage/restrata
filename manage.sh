#!/usr/bin/env bash
# =============================================================================
# manage.sh — управление контейнером restrata, проверка VRAM/RAM (VmLck),
# диагностика Btrfs (отсутствие сжатия и CoW), тест скорости и смена модели.
# =============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="${REPO_ROOT}/docker-compose.run.yml"
WEB_OVERRIDE_FILE="${REPO_ROOT}/docker-compose.web.yml"
NATIVE_WEB_DIR="${REPO_ROOT}/web-native"
IMAGE_NAME="fastforsage/restrata-gfx906:latest"
ENV_FILE="${REPO_ROOT}/.env"

# shellcheck source=scripts/btrfs-helper.sh
source "${REPO_ROOT}/scripts/btrfs-helper.sh"

compose_cmd() {
  local files=(-f "${COMPOSE_FILE}")
  # The image contains the patched UI and downloader. Legacy host mounts are
  # opt-in: otherwise stale host files silently mask the updated image.
  if [[ "${RESTRATA_HOST_WEB_OVERRIDE:-0}" == "1" && -f "${NATIVE_WEB_DIR}/index.html" && -f "${WEB_OVERRIDE_FILE}" ]]; then
    files+=(-f "${WEB_OVERRIDE_FILE}")
  fi
  if [[ -f "${ENV_FILE}" ]]; then
    docker compose --env-file "${ENV_FILE}" "${files[@]}" "$@"
  else
    docker compose "${files[@]}" "$@"
  fi
}

# Извлечь serve/web из образа в ./web-native (если нет или образ обновился)
# и вшить в родной index.html тег panel.js + положить panel.js/panel-data.js.
ensure_native_web() {
  local img
  img="$(docker image inspect --format '{{.Id}}' "${IMAGE_NAME}" 2>/dev/null || true)"
  if [[ -z "${img}" ]]; then
    echo "[web-patch] образ ${IMAGE_NAME} не найден локально — встроим панель после docker pull"
    return 0
  fi
  if [[ ! -f "${NATIVE_WEB_DIR}/index.html" || "${img}" != "$(cat "${NATIVE_WEB_DIR}/.image-id" 2>/dev/null)" ]]; then
    echo "[web-patch] извлекаю serve/web из образа -> ${NATIVE_WEB_DIR#"${REPO_ROOT}"/}"
    mkdir -p "${NATIVE_WEB_DIR}"
    docker rm -f restrata-web-tmp >/dev/null 2>&1 || true
    docker create --name restrata-web-tmp "${IMAGE_NAME}" >/dev/null
    docker cp restrata-web-tmp:/workspace/terminal/serve/web/. "${NATIVE_WEB_DIR}/"
    docker rm -f restrata-web-tmp >/dev/null
    echo "${img}" > "${NATIVE_WEB_DIR}/.image-id"
  fi
  python3 "${REPO_ROOT}/scripts/patch-native-web.py" "${NATIVE_WEB_DIR}"
}

cmd_web_patch() { ensure_native_web; }

# Сетевые миграции: если существующий контейнер ссылается на сеть, которой больше нет
# (например, старая restrata_default после перехода на llm-net), `compose up
# --force-recreate` падает с "container ... is not connected to the network ...".
# Убираем контейнер сами — start/restart всё равно пересоздают его (force-recreate).
prep_network_migration() {
  local want net
  want="$(read_env_var STRATA_NETWORK "${ENV_FILE}")"
  want="${want:-llm-net}"
  if ! docker inspect -f '{{.Id}}' restrata >/dev/null 2>&1; then
    return 0
  fi
  net="$(docker inspect -f '{{range $k, $_ := .NetworkSettings.Networks}}{{$k}} {{end}}' restrata 2>/dev/null || true)"
  if [[ " ${net} " != *" ${want} "* ]]; then
    echo "[network] контейнер restrata смотрит на сеть «${net:-нет}», а нужна «${want}» — убираю старый контейнер (пересоздастся)"
    docker rm -f restrata >/dev/null 2>&1 || true
  fi
}

PORT="$(read_env_var STRATA_PORT "${ENV_FILE}")"
PORT="${PORT:-8085}"
API_TOKEN="$(read_env_var STRATA_API_TOKEN "${ENV_FILE}")"
# compose подставляет дефолт 1234, когда переменной в .env нет — синхронно здесь:
API_TOKEN="${API_TOKEN:-1234}"
MODELS_DIR="$(resolve_models_dir "${ENV_FILE}")"
DATA_DIR="$(resolve_data_dir "${ENV_FILE}" "${MODELS_DIR}")"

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
  if ! docker inspect -f '{{.State.Running}}' restrata 2>/dev/null | grep -q true; then
    echo "  Контейнер restrata остановлен."
    return 0
  fi
  # ВАЖНО: pgrep -f "strata-poly" самообманчиво матчит PID 1 (docker-init), т.к. его cmdline
  # содержит bootstrap-скрипт с упоминанием strata-poly. Ищем строго: точное имя процесса
  # (pgrep -x) или якорный путь бинарника в начале командной строки.
  local engine_pid
  engine_pid="$(docker exec restrata /bin/bash -c '
    pid="$(pgrep -x strata-poly | head -n 1 || true)"
    if [ -z "${pid}" ]; then
      pid="$(pgrep -f "^/usr/local/bin/strata-poly" | head -n 1 || true)"
    fi
    printf "%s" "${pid}"
  ' 2>/dev/null || true)"
  if [[ -z "${engine_pid}" ]]; then
    echo "  strata-poly ещё не запущен (сервер в процессе старта или выгружен)."
    return 0
  fi
  docker exec restrata /bin/bash -c '
    pid="${1}"
    awk "/^(Name|VmRSS|VmLck|VmSwap|Threads):/ {printf \"  %-10s %s %s\n\", \$1, \$2, \$3}" "/proc/${pid}/status"
    vmlck_kb="$(awk "/^VmLck:/ {print \$2}" "/proc/${pid}/status" 2>/dev/null || echo 0)"
    case "${vmlck_kb}" in
      ""|[[:alpha:]!_-]*) vmlck_kb=0 ;;
    esac
    if [ "${vmlck_kb}" -lt 1048576 ]; then
      if tr "\000" "\n" < "/proc/${pid}/cmdline" | grep -qx -- "--lock-experts"; then
        echo "  [!] VmLck < 1 GiB при --lock-experts: проверьте журнал текущей модели и свободную RAM."
      else
        echo "  [i] --lock-experts не запрошен; эксперты не обязаны быть залочены."
      fi
    fi
  ' engine-probe "${engine_pid}"
}

show_engine_log_memory_lines() {
  echo "=== Строки лога движка про раскладку экспертов (VRAM / RAM / диск) ==="
  docker exec restrata /bin/bash -c "grep -aiE 'lock|expert|mlock|ram|disk|staging' /data/strata.log 2>/dev/null | tail -n 30" 2>/dev/null || true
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
  echo
  print_btrfs_diagnostics "${MODELS_DIR}" "${DATA_DIR}"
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
  awk '$3 !~ /^(loop|ram|sr|dm-)/ {sum += $6 * 512} END {printf "%.0f", sum+0}' /proc/diskstats
}

read_swap_pages() {
  # Печатает "pswpin pswpout" одной строкой. Вызывать так:
  #   read -r var_in var_out <<< "$(read_swap_pages)"
  awk '$1 == "pswpin" {a = $2} $1 == "pswpout" {b = $2} END {printf "%d %d\n", a + 0, b + 0}' /proc/vmstat
}

snapshot_diskstats() {
  # "устройство  прочитано_байт" по всем реальным блочным устройствам
  awk '$3 !~ /^(loop|ram|sr|dm-)/ {print $3, $6 * 512}' /proc/diskstats
}

top_disk_deltas() {
  # $1/$2 — два снимка (до/после); печатает топ-5 устройств по дельте чтений
  awk 'NR==FNR { dev[$1] = $2; next } ($1 in dev) { d = $2 - dev[$1]; if (d > 0) printf "%d %s\n", d, $1 }' "$1" "$2" | sort -rn | head -n 5
}

cmd_disk_check() {
  echo "=== Проверка работы строго из VRAM + RAM (0 чтений весов с диска) ==="
  show_gpu_and_ram
  echo
  echo "[manage] Прогревочный запрос (первый запрос после старта может подчитать служебные данные — его не считаем)..."
  run_inference_probe

  local b0 b1 delta_kb
  local s0_in s0_out s1_in s1_out swap_in_kb swap_out_kb
  local -a disk_before=() disk_after=()
  b0="$(read_blk_bytes)"
  read -r s0_in s0_out <<< "$(read_swap_pages)"
  mapfile -t disk_before < <(snapshot_diskstats)
  run_inference_probe
  b1="$(read_blk_bytes)"
  read -r s1_in s1_out <<< "$(read_swap_pages)"
  mapfile -t disk_after < <(snapshot_diskstats)
  delta_kb=$(( (b1 - b0) / 1024 ))
  swap_in_kb=$(( (s1_in - s0_in) * 4 ))
  swap_out_kb=$(( (s1_out - s0_out) * 4 ))

  echo
  echo "=== Итог замера диска за время ВТОРОГО (измеряемого) запроса: прочитано ${delta_kb} КиБ ==="
  echo "Топ устройств по чтению за это время (чтение весов выглядело бы как сотни МиБ - ГиБ):"
  top_disk_deltas <(printf '%s\n' "${disk_before[@]}") <(printf '%s\n' "${disk_after[@]}") \
    | awk '{printf "  %10.1f МиБ  %s\n", $1/1048576, $2}'
  echo
  if (( swap_in_kb > 1024 || swap_out_kb > 1024 )); then
    echo "ВНИМАНИЕ: за запрос подкачивался SWAP (in ${swap_in_kb} КиБ / out ${swap_out_kb} КиБ)."
    echo "  На хосте мало свободной RAM: закройте лишние приложения или уменьшите STRATA_CONV_CACHE_MIB в .env, затем ./manage.sh restart"
  elif (( swap_in_kb > 0 || swap_out_kb > 0 )); then
    echo "SWAP: in ${swap_in_kb} КиБ / out ${swap_out_kb} КиБ — единичные страницы, в пределах шума."
  fi
  if (( delta_kb < 1024 )); then
    echo "ОТЛИЧНО: веса модели НЕ читаются с диска (100% работают из VRAM + залоченной RAM)!"
  elif (( delta_kb < 65536 )); then
    echo "ХОРОШО: это фоновый шум хоста (рабочий стол / Docker / журналы), а НЕ чтение весов модели."
    echo "  Если бы движок читал эксперты с диска, счётчики росли бы на сотни МиБ за один запрос:"
    echo "  промах кэша = чтение целого эксперта (~2 МиБ), а при expert cache hit 9X% промахов тысячи."
    echo "  Контроль: 'expert cache ~9X% hit' в ./manage.sh logs и VmLck ~10 ГБ в статусе выше."
  else
    echo "ВНИМАНИЕ: зафиксировано чтение ${delta_kb} КиБ с диска. Разбираемся ниже..."
    echo
    show_gpu_and_ram
    echo
    show_engine_log_memory_lines
    echo
    echo "[manage] Подсказки по результату:"
    echo "  1) Если выше VmLck < 1 GiB — mlock не сработал. Проверьте free -h на хосте:"
    echo "     под млок ~10.2 ГБ + кэш диалогов 4 ГБ + Python/Docker нужно ~17-18 ГБ свободных."
    echo "  2) Если в строках лога движка есть 'from disk' — часть экспертов осталась на диске:"
    echo "     движку не хватило свободной RAM при старте. Освободите RAM и сделайте ./manage.sh restart"
    echo "  3) Первые 1-2 запроса после старта всегда могут подчитывать служебные файлы —"
    echo "     судить нужно по этому (второму) замеру."
  fi
}

cmd_btrfs_check() {
  print_btrfs_diagnostics "${MODELS_DIR}" "${DATA_DIR}"
}

cmd_cuda_check() {
  echo "=== Проверка отсутствия CUDA-остатков (движок должен быть чистым HIP/ROCm) ==="
  if ! docker inspect -f '{{.State.Running}}' restrata 2>/dev/null | grep -q true; then
    echo "  Контейнер restrata не запущен (./manage.sh start)."
    return 0
  fi

  echo "--- Динамические зависимости бинаря (CUDA/NVML быть НЕ должно) ---"
  docker exec restrata ldd /usr/local/bin/restrata 2>/dev/null | sed 's/^/  /'

  local cuda_libs cu_syms hip_syms loaded
  cuda_libs="$(docker exec restrata sh -c "ldd /usr/local/bin/restrata 2>/dev/null | grep -icE 'libcuda|libnvidia|libnv'" || echo 0)"
  if [[ "${cuda_libs}" == "0" ]]; then
    echo "  [OK] Ни одной CUDA/NVIDIA библиотеки не слинковано — весь GPU-путь идёт через HIP/ROCm."
  else
    echo "  [!] Найдены CUDA-библиотеки в зависимостях! Пришлите вывод выше в issue."
  fi

  echo
  echo "--- HIP/ROCm библиотеки, которые движок реально загрузил в память ---"
  loaded="$(docker exec restrata sh -c 'pid=$(pgrep -x restrata | head -1); [ -n "$pid" ] || pid=$(pgrep -x strata-poly | head -1); if [ -n "$pid" ]; then awk "{print \$6}" /proc/$pid/maps 2>/dev/null | grep -aoE "lib(hip|roc)[a-z0-9_.-]*\.so[0-9.]*" | sort -u; fi' 2>/dev/null || true)"
  if [[ -n "${loaded}" ]]; then
    echo "${loaded}" | sed 's/^/  loaded: /'
  else
    echo "  (движок сейчас не считает — запустите ./manage.sh test и повторите)"
  fi

  echo
  echo "--- Неразрешённые CUDA-символы в бинаре (должно быть 0: шим заменяет имена при компиляции) ---"
  cu_syms="$(docker exec restrata sh -c "nm -D /usr/local/bin/restrata 2>/dev/null | grep -cE ' U (cu[A-Z]|cuda)'" || echo 0)"
  hip_syms="$(docker exec restrata sh -c "nm -D /usr/local/bin/restrata 2>/dev/null | grep -cE ' U hip'" || echo 0)"
  echo "  неразрешённых CUDA-символов: ${cu_syms} (ожидаемо 0)"
  echo "  HIP-символов: ${hip_syms} (ожидаемо > 0)"
  if [[ "${cu_syms}" == "0" ]]; then
    echo "  [OK] 'CUDA-слой' скомпилирован в чистый HIP: hip_compat-заголовки заменяют cu*/cuda* имена"
    echo "       ещё на этапе компиляции — в рантайме нет переходников и накладных расходов."
  fi

  echo
  echo "--- ROCm-переменные окружения (специальные для gfx906) ---"
  docker exec restrata sh -c "env | grep -aE '^(HSA_|GPU_MAX|LD_LIBRARY)' | sort" 2>/dev/null | sed 's/^/  /'

  echo
  echo "--- VMM-флаги шима (единственное, где compat-слой меняет поведение) ---"
  echo "  STRATA_VMM_NO_PROMPT_LEND / STRATA_VMM_EQUAL_PIECES задаются в hip_compat/cuda.h при сборке."
  echo "  Эксперимент: переменная окружения STRATA_VMM_EQUAL_PIECES=0 может отдать VRAM выровненных"
  echo "  кусков expert-кэша под резидентных экспертов. Если в ./manage.sh perf-check строка"
  echo "  'N of 10496 routed experts in VRAM' вырастет — оставьте; движок упадёт — уберите."
}

cmd_perf_check() {
  echo "=== Сводка тюнинга strata-poly на gfx906 (из лога движка /data/strata.log) ==="
  echo "--- Загрузка и раскладка экспертов (VRAM / RAM / диск) ---"
  docker exec restrata /bin/bash -c "grep -aE 'loaded in|routed experts in VRAM|locked in RAM|from disk|staging buffer|expert cache [0-9]' /data/strata.log 2>/dev/null | tail -n 12" 2>/dev/null || true
  echo
  echo "--- Геометрия модели и буферов ---"
  docker exec restrata /bin/bash -c "grep -aE 'KV cache: [0-9]+ bytes|GDN_MMA|engine priority|nice' /data/strata.log 2>/dev/null | tail -n 6" 2>/dev/null || true
  echo "  Ожидаемо: 'q8_0 KV cache: 544 bytes a row' = 2 KV-головы x 256 dim (геометрия Qwen3.6,"
  echo "  совместима с STRATA_HIP_VALUE_SPLIT и STRATA_HIP_SPLIT_ATTEND)."
  echo
  echo "--- Переключатели, скомпилированные в этот бинар ---"
  local found
  # strings в runtime-образе НЕТ (в Dockerfile нет binutils) — ищем литералы getenv
  # напрямую в файле: grep -a читает бинарь как текст, -o выдаёт только совпадения.
  found="$(docker exec restrata /bin/bash -c "grep -aoE 'STRATA_HIP_VALUE_SPLIT|STRATA_HIP_SPLIT_ATTEND|STRATA_ROUTE_TAIL_SKIP|STRATA_ENGINE_NICE' /usr/local/bin/strata-poly 2>/dev/null | sort -u" 2>/dev/null || true)"
  if [[ -n "${found}" ]]; then
    echo "${found}" | sed 's/^/  [OK] /'
  else
    echo "  [~] Литералов не найдено в бинар (grep -a пуст) — вероятно, эти переключатели читает serve-слой; их значения — в разделе ниже."
  fi
  echo
  echo "--- Значения переменных в контейнере ---"
  docker exec restrata /bin/bash -c "env | grep -aE '^STRATA_(HIP_VALUE_SPLIT|HIP_SPLIT_ATTEND|ROUTE_TAIL_SKIP|ENGINE_NICE)=' | sort" 2>/dev/null || true
  echo
  echo "--- Скорость последних запросов (берите 2-3-й после старта: первый - прогрев) ---"
  # Строки answering/done печатает serve-слой в stdout контейнера ([strata] ...),
  # в /data/strata.log их НЕТ — читаем из docker logs, не из файла:
  docker logs restrata --since 6h 2>&1 | grep -aE 'answering:|done: .* tok/s' | tail -n 8 || true
  echo
  echo "  A/B-методика: меняйте ОДИН переключатель в .env -> ./manage.sh restart -> один и тот же"
  echo "  длинный промпт (2-8К токенов) -> сравнивайте 'answering: ... tok/s' 2-го и 3-го запроса."
  echo "  Автопрогон всех вариантов: ./ab-prefill.sh (INSTALL.md §9.1; результат — ab-prefill-results-*.txt)."
}

# ------------------------------------------------------------------ вентиляторы
# sysfs читается из manage.sh напрямую на ХОСТЕ (скрипт и так запускается там);
# запись pwm требует root — fan-gpu сам перезапускает себя через sudo.
SYSFS_ROOT="${STRATA_SYSFS:-/sys}"

gpu_hwmons() {
  for card in "${SYSFS_ROOT}"/class/drm/card*; do
    [ -d "${card}/device/hwmon" ] || continue
    for hw in "${card}"/device/hwmon/hwmon*; do
      [ -d "${hw}" ] && echo "${hw}"
    done
  done 2>/dev/null
}

hwmon_summary() {
  local hw="$1" tag="$2" chip t pwm en rpm i
  chip="$(cat "${hw}/name" 2>/dev/null || echo '?')"
  echo "  [${tag}] ${chip} ($(readlink -f "${hw}" | xargs basename 2>/dev/null || echo "$hw"))"
  t="$(cat "${hw}/temp1_input" 2>/dev/null || true)"
  [[ -n "${t}" ]] && echo "      temp1: $((t / 1000))°C"
  for i in 1 2 3 4 5; do
    rpm="$(cat "${hw}/fan${i}_input" 2>/dev/null || true)"
    pwm="$(cat "${hw}/pwm${i}" 2>/dev/null || true)"
    en="$(cat "${hw}/pwm${i}_enable" 2>/dev/null || true)"
    [[ -z "${rpm}" && -z "${pwm}" ]] && continue
    local mode="?"
    case "${en}" in 0) mode="off" ;; 1) mode="ручной" ;; 2|3|4|5) mode="авто" ;; *) mode="неизв." ;; esac
    [[ -n "${rpm}" ]] && printf '      fan%s: %s RPM' "${i}" "${rpm}"
    [[ -n "${pwm}" ]] && printf ' | pwm%s: %s (%d%%)' "${i}" "${pwm}" "$((pwm * 100 / 255))"
    [[ -n "${rpm}" || -n "${pwm}" ]] && echo " | ${mode}"
  done
}

cmd_fan_status() {
  echo "=== Вентиляторы: GPU (amdgpu hwmon) и материнская плата (хост, ${SYSFS_ROOT}) ==="
  local found_gpu=0
  local hw
  for hw in $(gpu_hwmons); do
    found_gpu=1
    hwmon_summary "${hw}" "GPU"
  done
  [[ "${found_gpu}" -eq 0 ]] && echo "  GPU: amdgpu hwmon не найден (карта не видна, драйвер не загружен?)"
  echo
  local bh bf have_board=0
  for bh in "${SYSFS_ROOT}"/class/hwmon/hwmon*; do
    [ -d "${bh}" ] || continue
    bf="$(ls "${bh}" 2>/dev/null | grep -cE '^(fan[0-9]+_input|pwm[0-9]+)$' || true)"
    [[ "${bf}" -eq 0 ]] && continue
    case "$(cat "${bh}/name" 2>/dev/null)" in amdgpu) continue ;; esac
    have_board=1
    hwmon_summary "${bh}" "плата"
  done
  if [[ "${have_board}" -eq 0 ]]; then
    echo "  Плата: чипы с fan/pwm не найдены. На хосте выполните: sudo apt install lm-sensors && sudo sensors-detect --auto"
    echo "        и подгрузите нужный модуль (nct6775 / it87) — см. INSTALL.md §13.3."
  fi
  echo
  if command -v ipmitool >/dev/null 2>&1; then
    echo "--- IPMI/BMC (серверные платы): датчики вентиляторов ---"
    ipmitool sensor 2>/dev/null | grep -iE 'fan|pwm' | sed 's/^/  /' || true
  else
    echo "--- IPMI: ipmitool не установлен (для серверных плат: sudo apt install ipmitool; INSTALL.md §13.4) ---"
  fi
  echo
  echo "  Управление турбиной GPU: ./manage.sh fan-gpu 70   (0-100%, sudo не нужен — скрипт сам попросит)"
  echo "  Вернуть авто-кривую VBIOS: ./manage.sh fan-gpu auto"
}

cmd_fan_gpu() {
  local arg="${1:-}"
  if [[ -z "${arg}" ]]; then
    echo "Использование: ./manage.sh fan-gpu <0-100|auto>" >&2
    return 1
  fi
  if [[ "${EUID}" -ne 0 && "${STRATA_FAN_NO_SUDO:-0}" != "1" ]]; then
    exec sudo "$0" "$@"
  fi
  local hw pct v en any=0
  for hw in $(gpu_hwmons); do
    [[ -e "${hw}/pwm1" ]] || continue
    any=1
    if [[ "${arg}" == "auto" ]]; then
      if echo 2 > "${hw}/pwm1_enable" 2>/dev/null; then
        echo "  ${hw}: pwm1_enable=2 (авто-кривая VBIOS)"
      else
        echo "  ${hw}: НЕ удалось вернуть авто (${hw}/pwm1_enable запись отклонена)" >&2
      fi
    else
      pct="${arg}"
      if ! [[ "${pct}" =~ ^[0-9]+$ ]] || [[ "${pct}" -lt 0 ]] || [[ "${pct}" -gt 100 ]]; then
        echo "Ожидался процент 0-100 или 'auto', получено: ${arg}" >&2
        return 1
      fi
      v=$((pct * 255 / 100))
      if echo 1 > "${hw}/pwm1_enable" 2>/dev/null && echo "${v}" > "${hw}/pwm1" 2>/dev/null; then
        echo "  ${hw}: ручной режим, pwm1=${v} (~${pct}%)"
      else
        echo "  ${hw}: запись pwm отклонена ядром — у этого VBIOS нет fan-таблицы" >&2
        echo "      (частый случай MI50: пассивная карта или стёртый VBIOS; см. INSTALL.md §13.2)" >&2
      fi
    fi
  done
  if [[ "${any}" -eq 0 ]]; then
    echo "Ни один amdgpu hwmon не предоставил pwm1." >&2
    echo "Если карта с турбиной — проверьте 'fan-status' и dmesg | grep -i amdgpu." >&2
    echo "Если карта пассивная (без турбины) — управлять нечем: разъём fan на PCB не запаян," >&2
    echo "любой самодельный вентилятор на нём получает 12 В напрямую (100%) — см. INSTALL.md §13.2." >&2
    return 1
  fi
}

cmd_btrfs_fix() {
  local target_arg="${1:-}"
  prepare_uncompressed_dir "${MODELS_DIR}"
  prepare_uncompressed_dir "${MODELS_DIR}/.strata"
  prepare_uncompressed_dir "${DATA_DIR}"
  prepare_uncompressed_dir "${MODELS_DIR}/.strata/configs"
  prepare_uncompressed_dir "${MODELS_DIR}/.tmp"

  if [[ -n "${target_arg}" ]]; then
    local fpath="${target_arg}"
    [[ ! -e "${fpath}" && -e "${MODELS_DIR}/${target_arg}" ]] && fpath="${MODELS_DIR}/${target_arg}"
    rewrite_file_uncompressed_btrfs "${fpath}"
  else
    shopt -s nullglob
    local ggufs=("${MODELS_DIR}"/*.gguf)
    shopt -u nullglob
    if (( ${#ggufs[@]} == 0 )); then
      echo "[btrfs-fix] Папка ${MODELS_DIR} подготовлена с флагом +C (NODATACOW). Новые .gguf будут писаться без сжатия."
      return 0
    fi
    local f
    for f in "${ggufs[@]}"; do
      if [[ -L "${f}" ]] || ! has_nocow_flag "${f}"; then
        rewrite_file_uncompressed_btrfs "${f}"
      else
        echo "[btrfs-fix] $(basename "${f}") уже имеет флаг +C — перезапись не требуется."
      fi
    done
  fi
}

cmd_models() {
  local current
  current="$(read_env_var STRATA_MODEL "${ENV_FILE}")"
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
    echo "Использование: ./manage.sh switch <ornith|nail|kat|tiel|ornith-compact|qwopus|qwen35|qwen4|inkling|pplx|ИмяФайла.gguf>" >&2
    exit 2
  fi
  if [[ ! -f "${ENV_FILE}" && -f "${REPO_ROOT}/.env.example" ]]; then
    cp "${REPO_ROOT}/.env.example" "${ENV_FILE}"
    sed -i "s|^MODELS_DIR=.*|MODELS_DIR=${MODELS_DIR}|" "${ENV_FILE}"
    sed -i "s|^DATA_DIR=.*|DATA_DIR=${DATA_DIR}|" "${ENV_FILE}"
    sed -i "s|^CONFIGS_DIR=.*|CONFIGS_DIR=${MODELS_DIR}/.strata/configs|" "${ENV_FILE}"
  fi
  case "${target}" in
    ornith|ornith-quality|ornith-compact|nail|kat|tiel|qwopus|qwen35|qwen4|inkling|pplx)
      "${REPO_ROOT}/scripts/download-model.sh" --preset "${target}" --dir "${MODELS_DIR}"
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
  compose_cmd up -d --force-recreate --remove-orphans
  echo "[manage] Готово! Следить за загрузкой: ./manage.sh logs"
}

usage() {
  cat <<'EOF'
Использование: ./manage.sh <команда>

Команды:
  status                 Статус контейнера, /health, VRAM карты, VmLck в RAM и Btrfs (+C)
  start                  Запустить контейнер (docker compose up -d)
  stop                   Корректно остановить контейнер (с сохранением expert-profile.txt)
  restart                Перезапустить контейнер с перечитыванием .env
  pull                   Обновить образ fastforsage/restrata-gfx906:latest из Docker Hub
  logs                   Поток логов сервера и движка (Ctrl+C для выхода)
  test                   Отправить проверочный запрос на генерацию кода на русском и замерить ток/с
  disk-check             Проверить VmLck, Btrfs и убедиться, что за время ответа с SSD читается 0 КиБ
  perf-check             # сводка тюнинга: раскладка экспертов, staging, переключатели, скорость
  cuda-check              # проверить отсутствие CUDA-остатков в бинаре (чистый HIP/ROCm)
  fan-status              # обороты/температуры: турбина GPU + чипы вентиляторов платы
  fan-gpu <0-100|auto>    # задать обороты турбины MI50 вручную / вернуть авто-кривую VBIOS
  web-patch               # (пере)встроить панель «Система» в родной веб :8085 (после обновления образа)
  #   + качалка: downloader внутри контейнера, API — /api/downloads на :8085
  btrfs-check            Проверить флаги +C (NODATACOW), compression=none и экстенты в /home/admin/models
  btrfs-fix [Файл.gguf]  Выставить +C на папки и переписать сжатые .gguf без сжатия (cp --reflink=never)
  models                 Показать скачанные .gguf в папке моделей и текущую активную модель
  switch <пресет|файл>   Скачать/переключить модель (ornith, ornith-compact, nail, kat, tiel, qwopus, qwen35, qwen4, inkling, pplx или Имя.gguf) и перезапустить
EOF
}

ACTION="${1:-status}"
shift || true

case "${ACTION}" in
  status)      cmd_status ;;
  start)       if [[ "${RESTRATA_HOST_WEB_OVERRIDE:-0}" == "1" ]]; then ensure_native_web; fi; prep_network_migration; compose_cmd up -d --remove-orphans && cmd_status ;;
  stop)        compose_cmd stop ;;
  restart)     if [[ "${RESTRATA_HOST_WEB_OVERRIDE:-0}" == "1" ]]; then ensure_native_web; fi; prep_network_migration; compose_cmd up -d --force-recreate --remove-orphans ;;
  pull)        compose_cmd pull ;;
  logs)        compose_cmd logs -f --tail=100 ;;
  test)        cmd_test ;;
  disk-check)  cmd_disk_check ;;
  perf-check)  cmd_perf_check ;;
  cuda-check)  cmd_cuda_check ;;
  fan-status)  cmd_fan_status ;;
  web-patch)   cmd_web_patch ;;
  fan-gpu)     cmd_fan_gpu "$@" ;;
  btrfs-check) cmd_btrfs_check ;;
  btrfs-fix)   cmd_btrfs_fix "${1:-}" ;;
  models)      cmd_models ;;
  switch)      cmd_switch "${1:-}" ;;
  -h|--help|help) usage ;;
  *)
    echo "[manage] Неизвестная команда: ${ACTION}" >&2
    usage >&2
    exit 2
    ;;
esac
