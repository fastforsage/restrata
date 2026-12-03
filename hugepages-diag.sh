#!/usr/bin/env bash
# =============================================================================
# hugepages-diag.sh — диагностика старта с пулом huge pages (vm.nr_hugepages).
#
# Зачем: после выделения пула (6144 стр. = 12 ГиБ) старт движка может идти
# минутами — холодное чтение модели после drop_caches и после дропа кэша,
# который make_room делает на каждом старте, пока пул занимает MemFree.
# Лог при этом append-only и подсказывает устаревшие строки прошлого старта
# («loaded in 7.3 s»), а strata-poly не печатает narrate-маркеры — видны одни
# heartbeat'ы «still starting (N s)». Скрипт собирает все сигналы в одно место
# и печатает вердикт: ЖДАТЬ старт или ОТКАТИТЬ пул.
#
# Ничего не меняет — только читает. Запуск на хосте рига:
#     ./hugepages-diag.sh
# Пришлите вывод целиком — по нему видно и причину, и решение.
#
# Правила вердикта (скрипт применяет их к текущим данным):
#   * health отвечает и HugePages_Free < Total  → пул занят → замер baseline;
#   * health отвечает, а Free = Total           → пул пустует → откат;
#   * старт < 10 мин и движок читает/считает   → ждать (норма холодного чтения);
#   * старт > 15 мин или движок молчит         → откат;
#   * в логе «MAP_HUGETLB unavailable»          → пул меньше арены → --pages больше
#     или откат;
#   * в логе «not enough RAM» / «it needs»      → откат (12 ГиБ вернутся);
#   * «memory guard: the engine was paused»     → pacer делал SIGSTOP ≤30 с, норма.
# =============================================================================
set -u

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/btrfs-helper.sh
source "${REPO_ROOT}/scripts/btrfs-helper.sh"

ENV_FILE="${REPO_ROOT}/.env"
CONTAINER="restrata"
LOG="/data/strata.log"
PORT="$(read_env_var STRATA_PORT "${ENV_FILE}")"
PORT="${PORT:-8085}"

section() { printf '\n=== %s ===\n' "$1"; }
kv()      { printf '  %-28s %s\n' "$1" "$2"; }
num()     { case "$1" in ''|*[!0-9]*) printf '0' ;; *) printf '%s' "$1" ;; esac; }

container_running() {
  docker inspect -f '{{.State.Running}}' "${CONTAINER}" 2>/dev/null | grep -q true
}

# значение KEY=VALUE из вывода пробника
probe_get() { printf '%s\n' "$1" | sed -n "s/^$2=//p" | head -n 1; }

# ---------------------------------------------------------------- 0. общий статус
section "0. ./manage.sh status (compose ps, health, VRAM/RAM/VmLck, btrfs)"
timeout 30 "${REPO_ROOT}/manage.sh" status 2>&1 || \
  echo "  (manage.sh status не завершился за 30 с — продолжаем)"

# ---------------------------------------------------------------- 1. пул и память
section "1. Пул huge pages, health и память хоста"
HEALTH=0
if curl -fsS -m 3 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then
  HEALTH=1
fi
kv "health :${PORT}:" "$([ "${HEALTH}" = 1 ] && echo 'ok — сервер отвечает' || echo 'нет ответа')"
HP_TOTAL="$(num "$(awk '/^HugePages_Total:/{print $2}' /proc/meminfo)")"
HP_FREE="$(num "$(awk '/^HugePages_Free:/{print $2}' /proc/meminfo)")"
HP_RSVD="$(num "$(awk '/^HugePages_Rsvd:/{print $2}' /proc/meminfo)")"
MEM_FREE="$(num "$(awk '/^MemFree:/{print $2}' /proc/meminfo)")"
MEM_AVAIL="$(num "$(awk '/^MemAvailable:/{print $2}' /proc/meminfo)")"
SWAP_TOTAL="$(num "$(awk '/^SwapTotal:/{print $2}' /proc/meminfo)")"
SWAP_FREE="$(num "$(awk '/^SwapFree:/{print $2}' /proc/meminfo)")"
HP_TAKEN=$((HP_TOTAL - HP_FREE))
SWAP_USED=$((SWAP_TOTAL - SWAP_FREE))
kv "HugePages_Total:" "${HP_TOTAL} стр. = $((HP_TOTAL * 2)) МиБ (выделено в пул)"
kv "HugePages_Free:" "${HP_FREE} стр. = $((HP_FREE * 2)) МиБ (ещё никем не взяты)"
kv "HugePages_Rsvd:" "${HP_RSVD} стр. (мапнуто, но не прочитано)"
kv "занято из пула:" "${HP_TAKEN} стр. = $((HP_TAKEN * 2)) МиБ  ← Total − Free"
kv "MemFree:" "$((MEM_FREE / 1024)) МиБ"
kv "MemAvailable:" "$((MEM_AVAIL / 1024)) МиБ"
kv "Своп:" "$((SWAP_USED / 1024)) МиБ занято из $((SWAP_TOTAL / 1024)) МиБ"
echo "  Занято = Total−Free: страницы взял кто-то из процессов (движок при старте)."
echo "  Free = Total при живом движке → пул НИКТО не использует (см. вердикт)."

# ---------------------------------------------------------------- 2. процесс движка
section "2. Процесс движка: работает или висит (замер 5 с)"
ENGINE_PID=""
DELTA_CPU=0
DELTA_READ=0
DELTA_MAJFLT=0
WCHAN=""
if container_running; then
  PROBE="$(docker exec "${CONTAINER}" /bin/bash -c '
    pid="$(pgrep -x strata-poly | head -n 1 || true)"
    if [ -z "${pid}" ]; then
      pid="$(pgrep -f "^/usr/local/bin/strata-poly" | head -n 1 || true)"
    fi
    if [ -z "${pid}" ]; then
      echo "PID="
      exit 0
    fi
    echo "PID=${pid}"
    grep -E "^(State|VmRSS|VmLck|VmSwap|Threads):" "/proc/${pid}/status" 2>/dev/null || true
    echo "wchan=$(cat "/proc/${pid}/wchan" 2>/dev/null || echo "?")"
    cpu1="$(awk "{print \$14 + \$15}" "/proc/${pid}/stat" 2>/dev/null || echo 0)"
    rd1="$(awk "/^read_bytes:/ {print \$2}" "/proc/${pid}/io" 2>/dev/null || echo 0)"
    mf1="$(awk "{print \$12}" "/proc/${pid}/stat" 2>/dev/null || echo 0)"
    sleep 5
    cpu2="$(awk "{print \$14 + \$15}" "/proc/${pid}/stat" 2>/dev/null || echo 0)"
    rd2="$(awk "/^read_bytes:/ {print \$2}" "/proc/${pid}/io" 2>/dev/null || echo 0)"
    mf2="$(awk "{print \$12}" "/proc/${pid}/stat" 2>/dev/null || echo 0)"
    echo "DELTA_CPU=$((cpu2 - cpu1))"
    echo "DELTA_READ=$((rd2 - rd1))"
    echo "DELTA_MAJFLT=$((mf2 - mf1))"
    echo "READ_TOTAL=${rd2}"
    echo "MAJFLT_TOTAL=${mf2}"
  ' 2>/dev/null || true)"
  ENGINE_PID="$(probe_get "${PROBE}" PID)"
  WCHAN="$(probe_get "${PROBE}" wchan)"
  DELTA_CPU="$(num "$(probe_get "${PROBE}" DELTA_CPU)")"
  DELTA_READ="$(num "$(probe_get "${PROBE}" DELTA_READ)")"
  DELTA_MAJFLT="$(num "$(probe_get "${PROBE}" DELTA_MAJFLT)")"
  if [ -n "${ENGINE_PID}" ]; then
    printf '%s\n' "${PROBE}" | grep -E "^(State|VmRSS|VmLck|VmSwap|Threads):|^wchan=" | sed 's/^/  /'
    READ_TOTAL="$(num "$(probe_get "${PROBE}" READ_TOTAL)")"
    MAJFLT_TOTAL="$(num "$(probe_get "${PROBE}" MAJFLT_TOTAL)")"
    kv "за 5 с, CPU тиков:" "${DELTA_CPU}"
    kv "за 5 с, прочитано:" "$((DELTA_READ / 1024)) КиБ (read_bytes с диска)"
    kv "за 5 с, major-faults:" "${DELTA_MAJFLT} (страницы введены с диска)"
    kv "прочитано с диска всего:" "$((READ_TOTAL / 1048576)) МиБ (read_bytes процесса)"
    kv "введено с диска всего:" "≈ $((MAJFLT_TOTAL * 4096 / 1073741824)) ГБ (major-faults × 4 КиБ)"
    echo "  Процессы контейнера:"
    docker exec "${CONTAINER}" ps -eo pid,stat,etime,rss,args 2>/dev/null | head -n 12 | sed 's/^/    /' \
      || echo "    (ps недоступен)"
  else
    echo "  Процесс strata-poly в контейнере не найден (ещё не запущен или упал)."
  fi
else
  echo "  Контейнер ${CONTAINER} не запущен."
fi

# активен = хоть что-то двигалось за окно замера
DELTA_ACTIVE=0
[ "${DELTA_CPU}" -gt 0 ] && DELTA_ACTIVE=1
[ "${DELTA_READ}" -gt 0 ] && DELTA_ACTIVE=1
[ "${DELTA_MAJFLT}" -gt 0 ] && DELTA_ACTIVE=1

# ---------------------------------------------------------------- 3. лог с последнего старта
section "3. Лог движка с последнего старта ($LOG, только строки ПОСЛЕ него)"
AGE_S=""
LOAD_S=""
START_TS=""
SEG_LOADED=0
MARK_UNAVAIL=0
MARK_NORAM=0
MARK_FAIL=0
SEG_TAIL=""
if container_running; then
  LOGPROBE="$(docker exec "${CONTAINER}" /bin/bash -c '
    off="$(grep -an "engine started" /data/strata.log 2>/dev/null | tail -1 | cut -d: -f1)"
    if [ -z "${off}" ]; then
      echo "OFF="
      echo "AGE="
      echo "START_TS="
      echo "START_LINE="
      echo "SEG_LOADED=0"
      echo "MARK_UNAVAIL=0"
      echo "MARK_NORAM=0"
      echo "MARK_FAIL=0"
      echo "---SEG-TAIL---"
      echo "(строк engine started в логе нет — старт не начинался или лог не тот)"
      echo "---END-SEG---"
      exit 0
    fi
    echo "OFF=${off}"
    line="$(sed -n "${off}p" /data/strata.log 2>/dev/null)"
    echo "START_LINE=${line}"
    ts="$(printf "%s\n" "${line}" | sed -n "s/^\[strata\] \([^ ]* [^ ]*\) .*/\1/p")"
    echo "START_TS=${ts}"
    if [ -n "${ts}" ]; then
      start="$(date -d "${ts}" +%s 2>/dev/null || true)"
      if [ -n "${start}" ]; then
        echo "AGE=$(( $(date +%s) - start ))"
      else
        echo "AGE="
      fi
    else
      echo "AGE="
    fi
    seg() { tail -n "+${off}" /data/strata.log 2>/dev/null; }
    if seg | grep -aqE "loaded in|ready for requests|session is up|expert arena|loaded .*GiB at"; then
      echo "SEG_LOADED=1"
    else
      echo "SEG_LOADED=0"
    fi
    if seg | grep -aq "MAP_HUGETLB unavailable"; then echo "MARK_UNAVAIL=1"; else echo "MARK_UNAVAIL=0"; fi
    if seg | grep -aqE "not enough RAM|it needs .*GiB"; then echo "MARK_NORAM=1"; else echo "MARK_NORAM=0"; fi
    if seg | grep -aqE "ended before it was ready|ended without the server|Segmentation|Killed|Aborted|bad_alloc|terminate called"; then
      echo "MARK_FAIL=1"
    else
      echo "MARK_FAIL=0"
    fi
    loadline="$(seg | grep -a "loaded in" | tail -n 1)"
    echo "LOAD_S=$(printf "%s\n" "${loadline}" | sed -n "s/.*loaded in \([0-9][0-9.]*\) s.*/\1/p")"
    echo "---SEG-TAIL---"
    seg | tail -n 15
    echo "---END-SEG---"
  ' 2>/dev/null || true)"
  OFF="$(probe_get "${LOGPROBE}" OFF)"
  AGE_S="$(probe_get "${LOGPROBE}" AGE)"
  START_TS="$(probe_get "${LOGPROBE}" START_TS)"
  START_LINE="$(probe_get "${LOGPROBE}" START_LINE)"
  SEG_LOADED="$(num "$(probe_get "${LOGPROBE}" SEG_LOADED)")"
  LOAD_S="$(probe_get "${LOGPROBE}" LOAD_S)"
  MARK_UNAVAIL="$(num "$(probe_get "${LOGPROBE}" MARK_UNAVAIL)")"
  MARK_NORAM="$(num "$(probe_get "${LOGPROBE}" MARK_NORAM)")"
  MARK_FAIL="$(num "$(probe_get "${LOGPROBE}" MARK_FAIL)")"
  SEG_TAIL="$(printf '%s\n' "${LOGPROBE}" | sed -n '/^---SEG-TAIL---$/,/^---END-SEG---$/p' | sed '1d;$d')"
  kv "engine started (строка):" "${START_LINE:-нет}"
  if [ -n "${AGE_S}" ]; then
    kv "возраст старта:" "${AGE_S} с"
  else
    kv "возраст старта:" "не определён (нет строки engine started или date)"
  fi
  if [ -n "${LOAD_S}" ]; then
    kv "загрузка заняла:" "${LOAD_S} с (Engine::open)"
  fi
  kv "маркеры после старта:" "loaded/ready=${SEG_LOADED}  hugetlb-отказ=${MARK_UNAVAIL}  нехватка RAM=${MARK_NORAM}  отказ/краш=${MARK_FAIL}"
  echo "  Хвост лога текущего старта (где движок мог зависнуть):"
  if [ -n "${SEG_TAIL}" ]; then
    printf '%s\n' "${SEG_TAIL}" | sed 's/^/    /'
  else
    echo "    (пусто)"
  fi
else
  echo "  Контейнер не запущен — лог недоступен."
fi

# ---------------------------------------------------------------- 4. вывод контейнера
section "4. Вывод контейнера: heartbeat и memory guard"
PAUSED_N=0
LAST_HEARTBEAT=""
if container_running; then
  DLOG="$(docker logs --tail 120 "${CONTAINER}" 2>&1 | grep -aE \
    "still starting|memory guard|engine started|loading the model|ended before|ended without|PLE on|experts via mmap" \
    | tail -n 30 || true)"
  if [ -n "${DLOG}" ]; then
    printf '%s\n' "${DLOG}" | sed 's/^/  /'
  else
    echo "  (строк не найдено)"
  fi
  PAUSED_N="$(printf '%s\n' "${DLOG}" | grep -ac "engine was paused" || true)"
  LAST_HEARTBEAT="$(printf '%s\n' "${DLOG}" | grep -a "still starting" | tail -n 1 || true)"
  kv "последний heartbeat:" "${LAST_HEARTBEAT:-нет}"
  kv "пауз pacer (SIGSTOP):" "${PAUSED_N} в последних 120 строках"
else
  echo "  Контейнер не запущен."
fi

# ---------------------------------------------------------------- 5. давление памяти/диска
section "5. Давление на память и диск (PSI, за последние 10/60 с)"
if [ -r /proc/pressure/memory ]; then
  sed 's/^/  memory: /' /proc/pressure/memory
else
  echo "  (нет /proc/pressure/memory)"
fi
if [ -r /proc/pressure/io ]; then
  sed 's/^/  io:     /' /proc/pressure/io
else
  echo "  (нет /proc/pressure/io)"
fi
echo "  some avg10 > 10 — процесс(ы) реально страдают от нехватки/диска."
echo
echo "  OOM / убийства процессов (dmesg):"
if dmesg -T >/dev/null 2>&1; then
  OOM_LINES="$(dmesg -T 2>/dev/null | grep -aiE "killed process|out of memory|oom-kill" | tail -n 6 || true)"
  if [ -n "${OOM_LINES}" ]; then
    printf '%s\n' "${OOM_LINES}" | sed 's/^/    /'
  else
    echo "    (записей нет)"
  fi
else
  echo "    dmesg недоступен без root — при подозрении на OOM: sudo dmesg -T | grep -iE 'oom|killed' | tail"
fi

# ---------------------------------------------------------------- 6. вердикт
section "6. ВЕРДИКТ (health=${HEALTH}, пул: Total=${HP_TOTAL} Free=${HP_FREE})"
REASONS=()
REC=""
if [ "${MARK_FAIL}" = 1 ]; then
  REC="ОТКАТИТЬ"
  REASONS+=("лог движка: движок завершился при старте (краш/отказ) — хвост выше")
fi
if [ "${MARK_UNAVAIL}" = 1 ]; then
  REC="ОТКАТИТЬ"
  REASONS+=("лог: MAP_HUGETLB unavailable — пул меньше арены (нужен --pages больше либо откат)")
fi
if [ "${MARK_NORAM}" = 1 ]; then
  REC="ОТКАТИТЬ"
  REASONS+=("лог: движку не хватает RAM — пул отнимает 12 ГиБ")
fi

if [ -z "${REC}" ]; then
  if [ "${HEALTH}" = 1 ]; then
    if [ "${HP_TOTAL}" -eq 0 ]; then
      REC="ГОТОВО — замеряйте"
      REASONS+=("health отвечает (порт ${PORT})"
                "пула нет (HugePages_Total=0) — штатное состояние после отката")
      if [ -n "${LOAD_S}" ]; then
        REASONS+=("последняя загрузка заняла ${LOAD_S} с")
      fi
    elif [ "${HP_TAKEN}" -gt 0 ]; then
      REC="ГОТОВО — замеряйте"
      REASONS+=("health отвечает (порт ${PORT})"
                "пул занят: ${HP_TAKEN} стр. = $((HP_TAKEN * 2)) МиБ")
    else
      REC="ОТКАТИТЬ пул"
      REASONS+=("health отвечает, но HugePages_Free = Total — пул пустует"
                "strata-poly не вызывает MAP_HUGETLB (путь pinned.cu задействует только движок strata) → 12 ГиБ зарезервированы впустую")
      if [ -n "${LOAD_S}" ]; then
        REASONS+=("загрузка при пустом пуле шла ${LOAD_S} с — пул её только замедлял")
      fi
    fi
  else
    if [ -z "${AGE_S}" ] && [ -z "${ENGINE_PID}" ]; then
      REC="СМОТРЕТЬ ВЫШЕ"
      REASONS+=("health не отвечает, engine started в логе нет и процесса нет — старт не начинался (./manage.sh logs)")
    elif [ -n "${AGE_S}" ] && [ "${AGE_S}" -lt 600 ]; then
      if [ "${DELTA_ACTIVE}" = 1 ]; then
        REC="ЖДАТЬ"
        REASONS+=("старт идёт ${AGE_S} с (< 10 мин — норма холодного чтения после drop_caches/дропа кэша, INSTALL §9.4)"
                  "движок активен за 5 с: CPU +${DELTA_CPU} тиков, диск +$((DELTA_READ / 1024)) КиБ, major-faults +${DELTA_MAJFLT}"
                  "повторите ./hugepages-diag.sh через 2–3 мин")
      else
        REC="ЖДАТЬ (пока), но следите"
        REASONS+=("старт идёт ${AGE_S} с, однако движок за 5 с не читал и не считал"
                  "если так и останется к 15 мин — откатывайте пул и смотрите хвост лога")
      fi
    elif [ -n "${AGE_S}" ] && [ "${AGE_S}" -lt 900 ]; then
      if [ "${DELTA_ACTIVE}" = 1 ]; then
        REC="ЖДАТЬ (предельно)"
        REASONS+=("старт идёт ${AGE_S} с — это уже граница нормы (~10 мин)"
                  "движок ещё активен; если к 15 мин health не будет — ОТКАТИТЬ пул")
      else
        REC="ОТКАТИТЬ"
        REASONS+=("старт идёт ${AGE_S} с, и движок не активен — похоже на завис")
      fi
    elif [ -n "${AGE_S}" ]; then
      REC="ОТКАТИТЬ"
      REASONS+=("старт идёт ${AGE_S} с (> 15 мин) — дольше любой нормы")
    else
      REC="ЖДАТЬ (движок активен)"
      REASONS+=("engine started в логе не распознан, но процесс есть и работает — ждать")
    fi
  fi
fi

if [ "${HP_TAKEN}" -eq 0 ] && [ "${HP_TOTAL}" -gt 0 ] && [ "${HEALTH}" = 0 ]; then
  REASONS+=("HugePages_Free = Total — пул пустует: он только отнимает 12 ГиБ у чтения модели")
fi
if [ "${SWAP_USED}" -gt 0 ]; then
  REASONS+=("своп задействован: $((SWAP_USED / 1024)) МиБ — памяти не хватает (довод к откату)")
fi
if [ "$(num "${PAUSED_N}")" -gt 0 ]; then
  REASONS+=("pacer останавливал движок (SIGSTOP ≤30 с) — короткие паузы сам по себе нормальны")
fi
if [ "${SEG_LOADED}" = 1 ] && [ "${HEALTH}" = 0 ]; then
  REASONS+=("в логе уже есть строки загрузки после старта — движок пишет, см. хвост выше")
fi

echo
echo "  ═══ ${REC} ═══"
for r in ${REASONS[@]+"${REASONS[@]}"}; do
  echo "    • ${r}"
done

# ---------------------------------------------------------------- 7. команды
section "7. Команды"
if [ "${REC}" = "ОТКАТИТЬ" ] || [ "${REC}" = "ОТКАТИТЬ пул" ]; then
  echo "  Откат пула (12 ГиБ вернутся в обычную память):"
  echo "    echo vm.nr_hugepages=0 | sudo tee /etc/sysctl.d/99-strata.conf && sudo sysctl --system"
  echo "    ./manage.sh restart"
  echo "  Затем замер:"
  echo "    ./ab-prefill.sh --only baseline -t5000   # сравнивать с 307.7 от 03.12 09:51"
elif [ "${REC}" = "ЖДАТЬ" ] || [ "${REC}" = "ЖДАТЬ (пока), но следите" ] || [ "${REC}" = "ЖДАТЬ (предельно)" ]; then
  echo "  Ждём и перепроверяем:"
  echo "    ./hugepages-diag.sh                      # через 2–3 мин"
  echo "  Если старт перевалил за 15 мин — откат:"
  echo "    echo vm.nr_hugepages=0 | sudo tee /etc/sysctl.d/99-strata.conf && sudo sysctl --system && ./manage.sh restart"
  echo "  Замер после подъёма/отката:"
  echo "    ./ab-prefill.sh --only baseline -t5000   # сравнивать с 307.7 от 03.12 09:51"
else
  echo "  Замер:"
  echo "    ./ab-prefill.sh --only baseline -t5000   # сравнивать с 307.7 от 03.12 09:51"
  echo "  Откат пула (если он не нужен):"
  echo "    echo vm.nr_hugepages=0 | sudo tee /etc/sysctl.d/99-strata.conf && sudo sysctl --system && ./manage.sh restart"
fi
echo
echo "  Отладка make_room/pacer (ключи должны быть в docker-compose.run.yml, environment:):"
echo "    STRATA_OOMD_DEBUG=1   — почему make_room дропнул/не дропнул кэш"
echo "    STRATA_OOMD_ROOM=0    — не дропать кэш перед стартом (A/B: тёплый ли старт)"
echo "    STRATA_OOMD_TRIM=0    — не обрезать файлы при давлении памяти"
echo "    STRATA_OOMD_PACER=0   — выключить памятный пейсер целиком"
echo "  Полный лог и старт:"
echo "    docker exec restrata tail -n 100 ${LOG}"
echo "    ./manage.sh logs"
