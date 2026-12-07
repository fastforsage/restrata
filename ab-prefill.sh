#!/usr/bin/env bash
# ab-prefill.sh — автоматический A/B-замер префила strata-poly на gfx906
# (методика INSTALL.md §9.3, переключатели §9.1).
#
# Что делает: по очереди применяет к .env по одному переключателю, перезапускает
# контейнер (./manage.sh restart), шлёт длинные УНИКАЛЬНЫЕ промпты (прогрев + N замеров)
# и собирает строки движка
#   strata serve: prompt N tokens = R reused + K read in X ms (Y tok/s), ...
# из /data/strata.log. Y (tok/s) — и есть скорость префила; R (reused) должен быть 0.
#
# В конце .env возвращается в исходное состояние и контейнер перезапускается.
#
# Использование:
#   ./ab-prefill.sh                          # baseline + 4 варианта (~25–40 мин)
#   ./ab-prefill.sh --only baseline,split_attend
#   ./ab-prefill.sh -t 6000 -n 5             # промпт ~6000 токенов, 5 замеров на вариант
#   ./ab-prefill.sh --dry                    # без перезапусков: один прогон на текущем окружении
#
# Результат: таблица в stdout и файл ab-prefill-results-<время>.txt — его и скиньте.
# Пока идут прогрев и замеры, параллельно семплится GPU (amd-smi/rocm-smi раз в ~2 с):
# busy/частоты/ватты/температуры — секция «GPU-диагностика» в конце; в шапке отчёта —
# какой образ собран (для сравнения «старый/новый образ» из INSTALL §9.8.3).

set -u

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${REPO_ROOT}/.env"
BAK="${ENV_FILE}.ab-prefill.bak"
CONTAINER="restrata"
LOG="/data/strata.log"

REQUESTS=3
TARGET_TOKENS=4000
MAX_TOKENS=64
DRY=0
ONLY=""
OUT=""
GPU_PID=""
GPU_FILE=""

# вариант|KEY=VAL[,KEY=VAL...]  (baseline пустой = .env как есть)
VARIANTS=(
  "baseline|"
  "split_attend|STRATA_HIP_SPLIT_ATTEND=1"
  "prefill_fp32|STRATA_HIP_PREFILL_FP32=2"
  "stream_stage|STRATA_POLY_STREAM_STAGE=1"
  "prompt_blas|STRATA_POLY_PROMPT_BLAS=1"
)

usage() {
  awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "${BASH_SOURCE[0]}"
  exit 0
}

while [ $# -gt 0 ]; do
  case "$1" in
    # точные формы первыми: -t* матчит и сам -t
    -n) REQUESTS="${2:?}"; shift 2 ;;
    -t) TARGET_TOKENS="${2:?}"; shift 2 ;;
    -k) MAX_TOKENS="${2:?}"; shift 2 ;;
    -o) OUT="${2:?}"; shift 2 ;;
    -n*) REQUESTS="${1#-n}"; shift ;;
    -t*) TARGET_TOKENS="${1#-t}"; shift ;;
    -k*) MAX_TOKENS="${1#-k}"; shift ;;
    -o*) OUT="${1#-o}"; shift ;;
    --only) ONLY="${2:?}"; shift 2 ;;
    --dry) DRY=1; shift ;;
    -h|--help) usage ;;
    *) echo "неизвестный аргумент: $1 (см. --help)" >&2; exit 2 ;;
  esac
done
for v in "$REQUESTS" "$TARGET_TOKENS" "$MAX_TOKENS"; do
  case "$v" in ''|*[!0-9]*) echo "нечисловое значение опции -n/-t/-k: '$v'" >&2; exit 2 ;; esac
done

log()  { printf '[ab] %s\n' "$*"; }
die()  { printf '[ab] ОШИБКА: %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- preflight
command -v curl >/dev/null || die "нет curl"
command -v python3 >/dev/null || die "нет python3"
[ -f "$ENV_FILE" ] || die ".env не найден — сначала ./manage.sh start"
docker inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null | grep -q true \
  || die "контейнер $CONTAINER не запущен — ./manage.sh start"

env_get() {  # как read_env_var в scripts/btrfs-helper.sh: без комментариев, кавычек и пробелов
  [ -f "$ENV_FILE" ] || return 0
  awk -F= -v k="$1" '$0 !~ /^[[:space:]]*#/ && $1 == k {
    sub(/^[^=]*=/, "", $0)
    gsub(/^[[:space:]]*["'\'']?|["'\'']?[[:space:]]*$/, "", $0)
    print $0; exit
  }' "$ENV_FILE"
}

PORT="$(env_get STRATA_PORT)"; PORT="${PORT:-8085}"
# compose подставляет дефолт 1234 и когда строки нет, и когда она пустая (${VAR:-1234}) —
# синхронно здесь (как manage.sh), иначе запрос уйдёт без ключа против сервера с ключом:
API_TOKEN="$(env_get STRATA_API_TOKEN)"
API_TOKEN="${API_TOKEN:-1234}"

# Проба ключа на живом сервере: GET /v1/status требует тот же ключ, что и /v1/chat/*.
# Порядок кандидатов: из .env -> 1234 -> без заголовка (сервер без ключа).
probe_auth() {
  local cand code any_answer=0 args=()
  for cand in "$API_TOKEN" "1234" ""; do
    args=()
    [ -n "$cand" ] && args=(-H "Authorization: Bearer ${cand}")
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 \
      ${args[@]+"${args[@]}"} "http://127.0.0.1:${PORT}/v1/status" 2>/dev/null || true)"
    [ -n "$code" ] || code=000
    if [ "$code" = "200" ]; then
      [ "$cand" != "$API_TOKEN" ] && log "ключ принят: '${cand:-<без заголовка>}' (проба /v1/status)"
      API_TOKEN="$cand"
      return 0
    fi
    [ "$code" != "000" ] && any_answer=1
  done
  if [ "$any_answer" -eq 1 ]; then
    die "сервер отвечает, но ни один ключ не принят (401) — проверьте STRATA_API_TOKEN в .env"
  fi
  log "сервер сейчас не отвечает — ключ проверит прогрев после старта"
  return 0
}
probe_auth

# В dry-режиме рестарта не будет: движок обязан уже отвечать
if [ "$DRY" -eq 1 ]; then
  curl -fsS --max-time 3 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1 \
    || die "движок не отвечает на /health — ./manage.sh start (в dry-режиме рестарта не будет)"
fi

if [ "$(sed -n 's/^HugePages_Total:[[:space:]]*//p' /proc/meminfo 2>/dev/null || echo 0)" = "0" ]; then
  log "подсказка: huge pages не выставлены — для restrata это НОРМА: пул poly не использует, замер стенда 307.7 (с пулом) → 344.2 (без), INSTALL.md §9.4"
fi

TMP="$(mktemp -d /tmp/ab-prefill.XXXXXX)"

restore_env() {
  if [ -f "$BAK" ]; then cp "$BAK" "$ENV_FILE"; fi
}
# EXIT: при любом выходе (успех, die, Ctrl-C) вернуть .env, если бэкап ещё лежит;
# на штатном пути бэкап удаляется перед финальной таблицей — сообщение не появится.
on_exit() {
  [ -n "${GPU_PID:-}" ] && { kill "$GPU_PID" 2>/dev/null || true; }
  rm -rf "$TMP"
  if [ -f "$BAK" ]; then
    restore_env
    printf '[ab] .env восстановлен из бэкапа; если контейнер перезапускался — ./manage.sh restart\n' >&2
  fi
}
trap on_exit EXIT
trap 'exit 130' INT TERM

cp "$ENV_FILE" "$BAK" || die "не удалось сделать бэкап .env"

env_set() {  # key value — upsert строки KEY=VAL в .env
  python3 - "$ENV_FILE" "$1" "$2" <<'PY'
import pathlib, sys
path, key, val = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
out, seen = [], False
for ln in lines:
    if ln.startswith(key + "="):
        out.append(f"{key}={val}"); seen = True
    else:
        out.append(ln)
if not seen:
    if out and out[-1].strip():
        out.append("")
    out.append(f"{key}={val}")
path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
}

# ---------------------------------------------------------------- запросы
build_prompt() {  # outfile seed target_tokens — уникальный текст для каждого seed
  python3 - "$1" "$2" "$3" <<'PY'
import random, sys
out, seed, target = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
pool = [
    "Серверная сборка ограничивает выделение памяти, поэтому драйвер держит крупные страницы отдельно.",
    "The attention pass reads the key cache once for every token in the batch.",
    "Профилировщик показывает, что копирование экспертов занимает больше времени, чем само умножение.",
    "Routing sends each token to the experts that its router picked for that layer.",
    "Чем длиннее промпт, тем заметнее доля staging-буфера в общем времени чтения.",
    "Matrix products on the tensor cores prefer whole tiles of a fixed shape.",
    "Контекст модели растёт, и свободной VRAM для кэша экспертов остаётся всё меньше.",
    "A checkpoint in RAM lets a conversation resume without reading its prompt again.",
    "Тестовый прогон повторяет запросы с одинаковой длиной, чтобы убрать шум первого запуска.",
    "Decode and prefill share the same card, so their timings interfere with each other.",
    "Настройка вентилятора держит температуру ниже порога троттлинга под нагрузкой.",
    "The tokenizer splits numbers and identifiers differently across model families.",
    "Медиана по нескольким запросам устойчивее среднего к единичным всплескам.",
    "Power limits reset after a reboot, so every session starts from the factory value.",
    "Системный промпт агента добавляет сотни токенов перед каждым пользовательским запросом.",
    "Batched prompt processing fills the scratch buffer and then releases it back.",
    "Кэш значений хранится в квантованном виде, и продукты внимания читают его напрямую.",
    "Throughput in tokens per second is the number the comparison table should show.",
    "Перезапуск контейнера перечитывает файл окружения и применяет новые значения.",
    "Expert cache pressure rises when the prompt batch widens beyond its usual size.",
    "Замер без прогрева занижает результат на первом запросе после загрузки модели.",
    "The engine logs one summary line per finished request with both rates.",
    "Один и тот же объём текста во всех вариантах делает сравнение честным.",
    "Large pages reduce page table walks while the locked arena is scanned.",
    "Слой за слоем attention отдаёт продукты в кэш состояния, и следующий блок читает его без копий.",
]
rng = random.Random(20261130 + seed)
order = pool[:]
rng.shuffle(order)
# target — заявленные токены; по замеру от 2026-12-03: при цели5000 выходило ~4155 (0.83),
# поэтому делим на25, а не на30 (RU/EN пул, nonce ~3 доп. токена на предложение)
need = max(10, round(target / 25))
words, idx, cycles = [], 0, 0
while len(words) < need:
    if idx == len(order):
        cycles += 1
        rng.shuffle(order)
        idx = 0
    s = order[idx]; idx += 1
    words.append(f"{s} ({seed}.{cycles}.{idx})")
with open(out, "w", encoding="utf-8") as f:
    f.write(" ".join(words))
PY
}

send_prompt() {  # $1 = файл с текстом промпта
  local pf="$1" payload auth=() err
  [ -n "$API_TOKEN" ] && auth=(-H "Authorization: Bearer ${API_TOKEN}")
  payload="$(python3 - "$pf" "$MAX_TOKENS" <<'PY'
import json, sys
text = open(sys.argv[1], encoding="utf-8").read()
print(json.dumps({"messages": [{"role": "user", "content": text}],
                  "temperature": 0, "max_tokens": int(sys.argv[2]), "stream": False}))
PY
)" || die "не собрался payload"
  if ! err="$(curl -fsS --max-time 600 -X POST "http://127.0.0.1:${PORT}/v1/chat/completions" \
      -H "Content-Type: application/json" ${auth[@]+"${auth[@]}"} -d "$payload" 2>&1 >/dev/null)"; then
    die "запрос не прошёл: ${err} (сервер не принял ключ; STRATA_API_TOKEN в .env — пустая строка тоже означает дефолт 1234)"
  fi
}

wait_health() {  # $1 — offset лога на момент старта. Подсказка смотрит ТОЛЬКО на
  # строки после него: лог append-only, иначе grep всего лога показывает старый
  # «loaded in 7.3 s» прошлого успешного старта, а не текущий.
  local t0=$SECONDS elapsed hint="" from="${1:-0}"
  while :; do
    if curl -fsS --max-time 3 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then
      log "health OK через $((SECONDS - t0)) с"
      return 0
    fi
    elapsed=$((SECONDS - t0))
    if [ "$elapsed" -gt 900 ]; then
      die "движок не поднялся за 15 мин (health ${PORT}) — ./manage.sh logs; при пуле huge pages: ./hugepages-diag.sh"
    fi
    if [ $((elapsed % 30)) -lt 5 ]; then
      # маркеры обоих движков: poly (loaded in / ready for requests), strata
      # (session is up / expert arena / hugetlb) и серверный memory guard
      hint="$(docker exec "$CONTAINER" sh -c "tail -n +$((from + 1)) $LOG 2>/dev/null | grep -aE 'loaded in|ready for requests|session is up|experts in VRAM|expert arena|hugetlb|MAP_HUGETLB unavailable|memory guard' | tail -n 1" 2>/dev/null || true)"
      if [ -z "$hint" ]; then
        # ни одного маркера — показать, где движок остановился: последняя строка
        # сегмента текущего старта
        hint="$(docker exec "$CONTAINER" sh -c "tail -n +$((from + 1)) $LOG 2>/dev/null | grep -a . | tail -n 1" 2>/dev/null || true)"
      fi
      log "ждём движок ${elapsed} с… ${hint:-с начала старта новых строк в логе нет}"
    fi
    sleep 5
  done
}

log_offset() {
  local n
  n="$(docker exec "$CONTAINER" sh -c "wc -l < $LOG" 2>/dev/null | tr -d ' \r\n' || true)"
  case "$n" in ''|*[!0-9]*) n=0 ;; esac
  printf '%s\n' "$n"
}

fetch_serve_lines() {  # $1 = offset строк лога
  docker exec "$CONTAINER" sh -c "tail -n +$(( $1 + 1 )) $LOG" 2>/dev/null \
    | grep -a 'strata serve: prompt' || true
}

# ---------------------------------------------------------------- варианты
wanted() {  # имя варианта входит в --only?
  [ -z "$ONLY" ] && return 0
  printf '%s' ",${ONLY}," | grep -q ",${1},"
}

[ -n "$OUT" ] || OUT="${REPO_ROOT}/ab-prefill-results-$(date +%Y%m%d-%H%M%S).txt"
MANIFEST="$TMP/manifest"
: > "$MANIFEST"

IMG_NAME="$(docker inspect -f '{{.Config.Image}}' "$CONTAINER" 2>/dev/null || true)"
IMG_NAME="${IMG_NAME:-fastforsage/restrata-gfx906:latest}"
IMG_CREATED="$(docker image inspect "$IMG_NAME" --format '{{.Created}}' 2>/dev/null | cut -d. -f1)"
{
  echo "# A/B-замер префила strata-poly — $(date '+%Y-%m-%d %H:%M %Z')"
  echo "# модель: $(env_get STRATA_MODEL) | context: $(env_get STRATA_CONTEXT) | порт: ${PORT}"
  echo "# образ: ${IMG_NAME} | создан: ${IMG_CREATED:-?} UTC"
  echo "# промпт-цель: ~${TARGET_TOKENS} токенов (оценка; факт — в строках прогрева), замеров: ${REQUESTS}, ответ: ${MAX_TOKENS} ток."
  echo "#"
} > "$OUT"
log "образ: ${IMG_NAME} (создан ${IMG_CREATED:-?} UTC)"

power_snapshot() {
  if command -v rocm-smi >/dev/null 2>&1; then
    rocm-smi --showpower --showtemp 2>/dev/null | grep -aiE 'power|temperature' | head -n 4 || true
  fi
}

# ---------------------------------------------------- GPU-семплер (rocm-smi)
# На окно прогрева+замеров раз в ~2 с пишем по картам: busy, sclk, mclk, ватты,
# край/джанкшн температуры. Итог — блок «GPU-диагностика» в отчёте: видно, упирается
# ли карта в лимит питания (INSTALL §9.8.2) или недогружена — тогда узкое место
# в ядрах (§9.7). rocm-smi читает sysfs, нагрузки замеру не даёт.
gpu_sample_once() {
  # Источники (каждый тик — оба, слияние в одном python):
  #   amd-smi metric -u -p -c -t --json — приоритет: официальная замена
  #     rocm-smi (ROCm ≥7), на риге не падает (rocm-smi кидает map::at на iGPU);
  #   rocm-smi JSON + Concise-текст — фолбэк и заполнитель: junction и страховка,
  #     если формат amd-smi сменился (rocm-smi в ROCm 10.1 объявлен устаревшим).
  local amjson json txt
  amjson=""
  if command -v amd-smi >/dev/null 2>&1; then
    amjson="$(amd-smi metric -u -p -c -t --json 2>/dev/null || true)"
  fi
  json="$(rocm-smi --showuse --showclocks --showpower --showtemp --json 2>/dev/null || true)"
  txt="$(rocm-smi 2>/dev/null || true)"
  [ -n "$amjson" ] || [ -n "$json" ] || [ -n "$txt" ] || return 0
  AMD_JSON="$amjson" ROCM_JSON="$json" ROCM_TXT="$txt" python3 -c '
import os, json, time, re
ts = int(time.time())

def num(v):
    if isinstance(v, dict):
        v = v.get("value")
        if v is None:
            return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).strip().rstrip("%")
    if not t or t.upper() == "N/A":
        return None
    try:
        return float(t)
    except Exception:
        return None

def norm(vv):
    t = str(vv).strip()
    return t.rstrip("%").split()[0] if t else "-"

data = {}

# ---------- rocm-smi: JSON ----------
try:
    d = json.loads(os.environ.get("ROCM_JSON", ""))
except Exception:
    d = None
if isinstance(d, dict):
    for card in sorted(d):
        v = d[card]
        if not isinstance(v, dict):
            continue
        def pick(keys, contains=None, avoid=None):
            for k in keys:
                if k in v:
                    t = norm(v[k])
                    if t != "-":
                        return t
            if contains:
                for k in v:
                    lk = k.lower()
                    if contains in lk and (avoid is None or avoid not in lk):
                        t = norm(v[k])
                        if t != "-":
                            return t
            return "-"
        f = {}
        f["busy"] = pick(("GPU use (%)", "GPU Utilization (%)", "GPU use"), contains="gpu use")
        f["sclk"] = pick(("Average Graphics Clock Frequency (MHz)", "Max Graphics Clock Frequency (MHz)",
                          "Current Graphics Clock Frequency (MHz)", "Average sclk (MHz)", "sclk (MHz)", "sclk"),
                         contains="graphics clock")
        f["mclk"] = pick(("Average Memory Clock Frequency (MHz)", "Current Memory Clock Frequency (MHz)",
                          "Average mclk (MHz)", "mclk (MHz)", "mclk"), contains="memory clock")
        f["power"] = pick(("Average Graphics Package Power (W)", "Average Package Power (W)",
                           "Current Graphics Package Power (W)", "Graphics Package Power (W)", "power (W)"),
                          contains="power", avoid="limit")
        f["tedge"] = pick(("Temperature (Sensor edge) (C)", "Temperature (Sensor edge)", "edge temp (C)"),
                          contains="sensor edge")
        f["tjunc"] = pick(("Temperature (Sensor junction) (C)", "Temperature (Sensor junction)", "junction temp (C)"),
                          contains="sensor junction")
        data[card] = f

# ---------- rocm-smi: текст Concise (формат рига) ----------
pat = re.compile(
    r"^\s*(\d+)\s+\d+\s+\S+\s+\S+\s+"
    r"(\S+)\s+(\S+)\s+"
    r"\S+\s+\S+\s+\S+\s+"
    r"(\S+)\s+(\S+)\s+"
    r"\S+\s+\S+\s+"
    r"(\S+)\s+"
    r"(\S+)\s+(\S+)\s*$")
def clean(x, *endings):
    t = str(x).strip()
    if t.upper() == "N/A" or t == "-":
        return "-"
    for e in endings:
        if t.lower().endswith(e.lower()):
            t = t[: -len(e)].strip()
            break
    return t or "-"
for ln in os.environ.get("ROCM_TXT", "").splitlines():
    m = pat.match(ln)
    if not m:
        continue
    card = "card" + m.group(1)
    f = data.setdefault(card, {})
    vals = {
        "tedge": clean(m.group(2), "\u00b0C", "C"),
        "power": clean(m.group(3), "W"),
        "sclk": clean(m.group(4), "Mhz", "MHz"),
        "mclk": clean(m.group(5), "Mhz", "MHz"),
        "busy": clean(m.group(8), "%"),
    }
    for k, val in vals.items():
        if f.get(k, "-") == "-" and val != "-":
            f[k] = val

# ---------- amd-smi: приоритетный overlay ----------
raw = os.environ.get("AMD_JSON", "")
try:
    a = json.loads(raw) if raw.strip() else None
except Exception:
    a = None
items = None
if isinstance(a, dict):
    for key in ("gpu_data", "gpus", "gpu"):
        if isinstance(a.get(key), list):
            items = a[key]
            break
    if items is None:
        for v in a.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                items = v
                break
    if items is None:
        items = [a]
elif isinstance(a, list):
    items = a
if items:
    for i, g in enumerate(items):
        if not isinstance(g, dict):
            continue
        idx = None
        for k in ("gpu", "index", "gpu_id", "id"):
            n = num(g.get(k))
            if n is not None and float(n).is_integer():
                idx = int(n)
                break
        card = "card%d" % (idx if idx is not None else i)
        leaves = []
        def walk(o, path):
            if isinstance(o, dict):
                for k, v in o.items():
                    walk(v, path + [str(k).lower()])
            elif isinstance(o, list):
                for v in o:
                    walk(v, path)
            else:
                leaves.append((".".join(path), o))
        walk(g, [])
        def find_any(preds, nonzero=False):
            for pred in preds:
                for path, v in leaves:
                    n = num(v)
                    if n is None:
                        continue
                    if nonzero and n == 0:
                        continue
                    if pred(path):
                        return n
            return None
        def last(path):
            return path.split(".")[-1]
        vals = {
            "busy": find_any([
                lambda p: "gfx" in p and ("usage" in p or "utiliz" in p),
                lambda p: ("usage" in p or "utiliz" in p) and "mem" not in p and "vram" not in p,
                lambda p: last(p) in ("usage", "utilization", "utiliz")]),
            "power": find_any([
                lambda p: "power" in p and "limit" not in p and "cap" not in p
                          and ("current" in p or "average" in p or "socket" in p or last(p) == "power"),
                lambda p: "power" in p and "limit" not in p and "cap" not in p], nonzero=True),
            "sclk": find_any([
                lambda p: "gfx" in p and "clock" in p and ("current" in p or "avg" in p or "average" in p),
                lambda p: "gfx" in p and "clock" in p,
                lambda p: "gfx" in p and last(p) in ("clock", "clk")]),
            "mclk": find_any([
                lambda p: ("mem" in p or "memory" in p) and ("clock" in p or "clk" in p)]),
            "tedge": find_any([
                lambda p: last(p) == "edge",
                lambda p: "edge" in p and "temp" in p]),
            "tjunc": find_any([
                lambda p: "hotspot" in p,
                lambda p: last(p) == "junction"]),
        }
        if any(v is not None for v in vals.values()):
            base = data.setdefault(card, {})
            for k, val in vals.items():
                if val is not None:
                    base[k] = "%g" % val

# ---------- emit ----------
for card in sorted(data):
    f = data[card]
    if f.get("busy", "-") == "-" and f.get("power", "-") == "-" and f.get("sclk", "-") == "-":
        continue
    print("%d\t%s\t%s\t%s\t%s\t%s\t%s\t%s" % (
        ts, card, f.get("busy", "-"), f.get("sclk", "-"), f.get("mclk", "-"),
        f.get("power", "-"), f.get("tedge", "-"), f.get("tjunc", "-")))
' || true
}

gpu_sampler_start() {
  command -v rocm-smi >/dev/null 2>&1 || { log "  GPU: rocm-smi не найден — семплер выключен"; return 0; }
  : > "$GPU_FILE"
  ( while :; do gpu_sample_once >> "$GPU_FILE"; sleep 2; done ) &
  GPU_PID=$!
}

gpu_sampler_stop() {
  if [ -n "$GPU_PID" ]; then
    kill "$GPU_PID" 2>/dev/null || true
    wait "$GPU_PID" 2>/dev/null || true
    GPU_PID=""
  fi
}

gpu_report() {  # $1 = файл сэмплов, $2 = файл блока для отчёта; в log — компакт по самой занятой карте
  local compact
  compact="$(python3 - "$1" "$2" <<'PY'
import sys, pathlib
src, dst = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
rows = []
if src.exists():
    for ln in src.read_text(encoding="utf-8", errors="replace").splitlines():
        p = ln.split("\t")
        if len(p) >= 8:
            rows.append(p)
def num(x):
    try:
        return float(x)
    except Exception:
        return None
if not rows:
    dst.write_text("нет сэмплов rocm-smi (флаги не поддержались или карта не видна)\n", encoding="utf-8")
    print("нет сэмплов rocm-smi")
    raise SystemExit
from collections import defaultdict
g = defaultdict(list)
for p in rows:
    b = num(p[2])
    if b is None:
        continue
    g[p[1]].append((b, num(p[3]), num(p[4]), num(p[5]), num(p[6]), num(p[7])))
if not g:
    dst.write_text("сэмплы есть, но числовых busy нет\n", encoding="utf-8")
    print("нет числовых данных")
    raise SystemExit
def avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None
def fmt(x, nd=0):
    return "—" if x is None else f"{x:.{nd}f}"
def stat(vals, unit, nd=0):
    a = avg(vals)
    m = max((x for x in vals if x is not None), default=None)
    if a is None and m is None:
        return None
    return f"средн {fmt(a, nd)} / max {fmt(m, nd)} {unit}"
main = max(g, key=lambda c: avg([x[0] for x in g[c]]) or 0)
ticks = len({p[0] for p in rows})
lines = [f"зондов {ticks} (строк {len(rows)}), период ~2 с (окно: прогрев + замеры)"]
for card in sorted(g):
    sm = g[card]
    bs = [x[0] for x in sm]
    loaded = [x for x in sm if x[0] >= 50]
    head = f"- {card}: busy {min(bs):.0f}–{max(bs):.0f}% (средн {sum(bs)/len(bs):.0f})"
    if loaded:
        parts = [q for q in (stat([x[3] for x in loaded], "Вт"),
                             stat([x[1] for x in loaded], "МГц")) if q]
        line = head + f"; под нагрузкой (busy≥50%, {len(loaded)} сэмплов): " + \
            (", ".join(parts) if parts else "нет чисел")
        tj = stat([x[5] for x in loaded], "°C")
        if tj:
            line += f"; junction {tj}"
        mc = avg([x[2] for x in loaded])
        if mc is not None:
            line += f"; mclk средн {mc:.0f} МГц"
        lines.append(line)
    else:
        lines.append(head + "; под нагрузкой сэмплов нет")
dst.write_text("\n".join(lines) + "\n", encoding="utf-8")
ms = g[main]
mbs = [x[0] for x in ms]
mloaded = [x for x in ms if x[0] >= 50]
msg = f"{main}: busy {min(mbs):.0f}–{max(mbs):.0f}% (средн {sum(mbs)/len(mbs):.0f})"
if mloaded:
    pw = stat([x[3] for x in mloaded], "Вт")
    if pw:
        msg += f", power {pw}"
    sc = stat([x[1] for x in mloaded], "МГц")
    if sc:
        msg += f", sclk {sc}"
    msg += f", сэмплов {len(ms)} (под нагрузкой {len(mloaded)})"
else:
    msg += ", нагрузки не было"
print(msg)
PY
)"
  log "  GPU: ${compact}"
}

run_variant() {  # $1 = имя, $2 = назначения KEY=VAL[,KEY=VAL]
  local name="$1" assigns="$2"
  local offset lines f="$TMP/${name}.lines"
  local i t0=$SECONDS pair pairs

  log "=== вариант: ${name}${assigns:+  ($assigns)} ==="
  cp "$BAK" "$ENV_FILE"
  if [ -n "$assigns" ]; then
    local pair
    IFS=',' read -ra pairs <<< "$assigns"
    for pair in "${pairs[@]}"; do
      env_set "${pair%%=*}" "${pair#*=}"
      log "  .env: ${pair}"
    done
  fi

  if [ "$DRY" -eq 0 ]; then
    local off0
    off0="$(log_offset)"
    "${REPO_ROOT}/manage.sh" restart || die "restart не прошёл (вариант $name)"
    wait_health "$off0"
  fi

  offset="$(log_offset)"
  [ "$offset" -gt 0 ] || die "не удалось получить offset лога $LOG (контейнер $CONTAINER?)"
  : > "$f"

  GPU_FILE="$TMP/${name}.gpu"
  gpu_sampler_start

  # прогрев (первый запрос после загрузки — не считаем)
  build_prompt "$TMP/warm.txt" 0 "$TARGET_TOKENS"
  log "  прогрев…"
  send_prompt "$TMP/warm.txt"
  sleep 1
  log "  прогрев: $(fetch_serve_lines "$offset" | head -n 1)"

  i=1
  while [ "$i" -le "$REQUESTS" ]; do
    build_prompt "$TMP/req.txt" "$i" "$TARGET_TOKENS"
    log "  замер $i/$REQUESTS…"
    send_prompt "$TMP/req.txt"
    i=$((i + 1))
  done

  sleep 2  # дать логу дописаться
  lines="$(fetch_serve_lines "$offset")"
  if [ -z "$lines" ]; then
    die "после запросов нет строк 'strata serve: prompt' в $LOG — пришлите лог вручную"
  fi
  printf '%s\n' "$lines" > "$f"
  gpu_sampler_stop
  gpu_report "$GPU_FILE" "$TMP/${name}.gpu.txt"

  {
    echo "## ${name}  (${assigns:-.env без изменений}, $((SECONDS - t0)) с на вариант)"
    power_snapshot | sed 's/^/   /'
    cat "$f"
    # подтверждения включения переключателей из лога этого запуска (если движок пишет)
    local engage
    engage="$(docker exec "$CONTAINER" sh -c "tail -n +$(( offset + 1 )) $LOG" 2>/dev/null \
      | grep -aE 'STRATA_POLY_STREAM_STAGE:|STAGED_TILES|rocBLAS' | head -n 3 || true)"
    if [ -n "$engage" ]; then
      echo "   подтверждение:"
      printf '%s\n' "$engage" | sed 's/^/     /'
    fi
    echo
  } >> "$OUT"

  printf '%s\t%s\n' "$name" "${assigns:-}" >> "$MANIFEST"
  log "  получено строк: $(wc -l < "$f" | tr -d ' ')"
}

log "переключатели: ${#VARIANTS[@]} шт; режим: $([ "$DRY" -eq 1 ] && echo 'dry (без перезапусков)' || echo 'полный')"

for spec in "${VARIANTS[@]}"; do
  name="${spec%%|*}"
  assigns="${spec#*|}"
  wanted "$name" || continue
  if [ "$DRY" -eq 1 ]; then
    [ "$name" = "baseline" ] || continue
  fi
  run_variant "$name" "$assigns"
done

# ---------------------------------------------------------------- возврат в исходное состояние
if [ "$DRY" -eq 0 ]; then
  log "возвращаю .env и перезапускаю контейнер…"
  restore_env
  off_final="$(log_offset)"
  "${REPO_ROOT}/manage.sh" restart >/dev/null || log "финальный restart не прошёл — выполните ./manage.sh restart вручную"
  wait_health "$off_final"
else
  restore_env
fi
rm -f "$BAK"

# ---------------------------------------------------------------- таблица
python3 - "$TMP" "$MANIFEST" "$REQUESTS" "$TARGET_TOKENS" "$OUT" <<'PY'
import re, sys, statistics, pathlib
tmp, manifest, n_req, target, out = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
pat = re.compile(
    r"strata serve: prompt (\d+) tokens = (\d+) reused \+ (\d+) read in (\d+) ms \(([\d.]+) tok/s\), "
    r"(\d+) generated in (\d+) ms \(([\d.]+) tok/s\)")
rows = []
for line in pathlib.Path(manifest).read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    name, assigns = line.split("\t", 1)
    f = pathlib.Path(tmp) / f"{name}.lines"
    got = []
    for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
        m = pat.search(ln)
        if m:
            got.append(dict(prompt=int(m[1]), reused=int(m[2]), read=int(m[3]), ms=int(m[4]),
                            pp=float(m[5]), gen=int(m[6]), gen_ms=int(m[7]), tg=float(m[8])))
    if not got:
        rows.append((name, assigns, None)); continue
    warm, meas = got[0], got[1:1 + n_req]
    if not meas:
        meas = got  # --dry без прогрева и т.п.
    pps = [r["pp"] for r in meas]
    tgs = [r["tg"] for r in meas if r["gen"] > 0]
    reused = sum(r["reused"] for r in meas)
    med = lambda xs: statistics.median(xs) if xs else float("nan")
    rows.append((name, assigns, dict(
        tokens=int(statistics.median([r["prompt"] for r in meas])),
        read=int(statistics.median([r["read"] for r in meas])),
        pp=med(pps), lo=min(pps), hi=max(pps), tg=med(tgs),
        reused=reused, n=len(meas), warm_pp=warm["pp"], warm_tokens=warm["prompt"])))

hdr = ("| вариант | что изменено | промпт токенов | prefill ток/с (медиана) | разброс | decode ток/с | reused | замеров |",
       "|---|---|---:|---:|---:|---:|---:|---:|")
table = [hdr[0], hdr[1]]
for name, assigns, s in rows:
    if s is None:
        table.append(f"| {name} | {assigns or '—'} | — | НЕТ ДАННЫХ | — | — | — | — |")
        continue
    warn = " ⚠️" if s["reused"] else ""
    table.append(
        f"| {name} | {assigns or 'как есть'} | {s['tokens']} | {s['pp']:.1f} "
        f"| {s['lo']:.1f}–{s['hi']:.1f} | {s['tg']:.1f} | {s['reused']}{warn} | {s['n']} |")

base = next((s for n, _, s in rows if n == "baseline" and s), None)
deltas = []
for name, _, s in rows:
    if s and base and name != "baseline" and base["pp"] > 0:
        deltas.append(f"  {name}: {s['pp'] - base['pp']:+.1f} ток/с ({100.0 * (s['pp'] / base['pp'] - 1):+.1f}%)")

any_reused = any(s["reused"] for _, _, s in rows if s)
gpu_secs = []
for name, _, _ in rows:
    gf = pathlib.Path(tmp) / f"{name}.gpu.txt"
    if gf.exists():
        body = gf.read_text(encoding="utf-8", errors="replace").rstrip()
        if body:
            gpu_secs += [f"### {name}", body, ""]
verdict = (
    "⚠️ reused ≠ 0 = prompt-cache попал в замер — результат недостоверен, перезапустите вариант."
    if any_reused else
    "✓ reused = 0 во всех вариантах — prompt-cache в замер не попал."
)
text = "\n".join([
    "", "## Итоговая таблица (prefill = чтение промпта)", "",
    *table, "",
    f"Прогрев (первый запрос, не в таблице): " +
    ", ".join(f"{n}={s['warm_pp']:.1f} ток/с" for n, _, s in rows if s), "",
    "Дельты к baseline:", *(deltas or ["  —"]), "",
    verdict, "",
    *(["## GPU-диагностика (amd-smi/rocm-smi, период ~2 с, окно прогрев + замеры)", ""]
      if gpu_secs else []),
    *gpu_secs,
])
with open(out, "a", encoding="utf-8") as f:
    f.write(text)
print(text)
PY

log "результаты: $OUT"
log "скиньте этот файл (или скопированную таблицу) в чат."
