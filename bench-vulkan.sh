#!/usr/bin/env bash
# bench-vulkan.sh — llama.cpp + Vulkan (RADV) против strata-poly: чистый замер скорости.
#
# Зачем: §9.7 доказал, что f32-сайты poly на квантованной Ornith недостижимы, а decode
# гибридный (10 496 экспертов: ~5452 в VRAM, ~5044 считаются на CPU — INSTALL, раздел
# про expert-profile). Референс — akandr/bc250: там та же семья моделей (qwen3.5-35b-a3b)
# гоняется llama.cpp+Vulkan; llama.cpp умеет нашу архитектуру (LLM_ARCH_QWEN35MOE).
# Дисциплина замера по bc250: llama-bench (медианы -r) + лог питания под нагрузкой.
#
# ЧЕСТНОСТЬ СРАВНЕНИЯ (читать до запуска):
#   * decode poly идёт с MTP-драфтами (drafts accepted ~85%) — у llama.cpp их, скорее
#     всего, нет; decode сравниваем с оговоркой. Prefill сравнивается честно.
#   * это другой движок со своими дефолтами (-b 2048, -ub 512): меряем стек как есть;
#     BATCH=1024 добавит -b/-ub 1024 для приближения к §9.3.
#   * лимит питания 190 Вт (BIOS): если на pp пики упираются в ~190 — потолок даёт BIOS;
#     если ~150 — дело в раскладке экспертов/переносах. Смотрит лог power.csv.
#
# Порядок:
#   1) ./manage.sh stop          # restrata держит VRAM — бенчу нужна вся карта
#   2) ./bench-vulkan.sh
#   3) ./manage.sh start
#
# Переменные: MODEL, IMAGE, PP, TG, REPEAT, NGL (auto|число слоёв), CPU_MOE (напр. 24),
#             BATCH (напр. 1024), FIT_MIB (запас при auto, по умолч. 1024), OUT (каталог)
#
# Тонкости (из исходника tools/llama-bench/llama-bench.cpp и прогона на риге):
#   * -ngl принимает только числа/ранги ("10-30+5"); "auto" — ошибка парсера.
#     Автоподбор в llama-bench сделан через -fitt: common_fit_params сам подбирает
#     число слоёв и n_ctx под память устройства. При NGL=auto флаг -ngl не передаётся.
#   * -dev: на риге два Vulkan-устройства — MI50 (uma:0) и iGPU Ryzen (uma:1, 25 ГБ
#     shared). Выбираем строго по признаку uma:0 (дискретная): по размеру памяти
#     НЕЛЬЗЯ — shared iGPU больше, чем VRAM MI50, и бенч уходил на встройку.
#   * питание: приоритет как в ab-prefill (rocm-smi --json проверен на риге; --csv
#     падал, sysfs power1_average не найден), фолбэк — sysfs hwmon.
set -u

MODEL="${MODEL:-/home/admin/models/Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf}"
IMAGE="${IMAGE:-ghcr.io/ggml-org/llama.cpp:full-vulkan}"
PP="${PP:-512,4096}"
TG="${TG:-128}"
REPEAT="${REPEAT:-3}"
NGL="${NGL:-auto}"
CPU_MOE="${CPU_MOE:-}"
BATCH="${BATCH:-}"
FIT_MIB="${FIT_MIB:-1024}"
OUT="${OUT:-bench-vulkan-$(date +%Y%m%d-%H%M%S)}"

die() { echo "FAIL: $*" >&2; exit 1; }
step() { printf '\n=== %s\n' "$*"; }

# Извлечь (power_W,sclk_MHz) из rocm-smi --json: максимум по картам (MI50 против iGPU),
# значения любых форматов ("123.4W", "123.4 W", dict) — ищем первое число.
json_power_sclk() {
    ROCM_JSON="$1" python3 -c '
import os, json, re, sys
try:
    d = json.loads(os.environ.get("ROCM_JSON", "") or "{}")
except Exception:
    sys.exit(0)

def num(t):
    m = re.search(r"-?\d+(?:\.\d+)?", str(t))
    return float(m.group()) if m else None

best_p, best_s = -1.0, None
if isinstance(d, dict):
    for v in d.values():
        if not isinstance(v, dict):
            continue
        p = s = None
        for k, t in v.items():
            lk = k.lower()
            if p is None and "power" in lk and "limit" not in lk:
                p = num(t)
            if s is None and ("sclk" in lk or "graphics clock" in lk):
                s = num(t)
        if p is not None and p > best_p:
            best_p, best_s = p, s
if best_p < 0:
    sys.exit(0)
print("%.1f,%s" % (best_p, "" if best_s is None else "%.0f" % best_s))' 2>/dev/null || true
}

step "0/4 преflight"
command -v docker >/dev/null || die "docker не найден"
command -v python3 >/dev/null || die "python3 не найден (нужен для разбора rocm-smi JSON)"
[ -f "$MODEL" ] || die "модель не найдена: $MODEL (запуск: MODEL=/путь/к.gguf ./bench-vulkan.sh)"
ls /usr/share/vulkan/icd.d/*.json >/dev/null 2>&1 ||
    die "Vulkan ICD не найден — нужен RADV (sudo apt install mesa-vulkan-drivers; ls /usr/share/vulkan/icd.d/)"
[ -e /dev/dri ] || die "/dev/dri отсутствует"
if docker ps --format '{{.Names}}' | grep -qx restrata; then
    die "контейнер restrata запущен и держит VRAM — сначала ./manage.sh stop (после бенча: ./manage.sh start)"
fi
echo "OK: модель ($(du -h "$MODEL" | cut -f1)), ICD на месте, /dev/dri есть, restrata остановлен"

mkdir -p "$OUT"
PWR=""
HB=""
trap '[ -n "$PWR" ] && kill "$PWR" 2>/dev/null; [ -n "$HB" ] && kill "$HB" 2>/dev/null' EXIT

# Heartbeat: каждые 10 с во время бенча — «висит или нет» без второго терминала.
# Строки таблицы растут = тесты идут; VRAM растёт = грузится модель; busy/ватты
# меняются = считает. Полная тишина + ноль изменений = стоп, Ctrl-C.
heartbeat() {
    local t0="$SECONDS" card="" tt rows u t v b p
    while :; do
        sleep 10
        rows="$(awk '/^\| /{n++} END{print (n > 2 ? n - 2 : 0)}' "$OUT/llama-bench.txt" 2>/dev/null || echo 0)"
        if [ -z "$card" ]; then
            # дискретная GPU = vram_total > 8 ГиБ (iGPU card0 ~0.5 ГиБ)
            for c in /sys/class/drm/card*; do
                tt="$(cat "$c/device/mem_info_vram_total" 2>/dev/null || echo 0)"
                if [ "${tt:-0}" -gt 8589934592 ] 2>/dev/null; then card="$c"; break; fi
            done
        fi
        v="-"
        b="-"
        if [ -n "$card" ]; then
            u="$(cat "$card/device/mem_info_vram_used" 2>/dev/null || true)"
            t="$(cat "$card/device/mem_info_vram_total" 2>/dev/null || true)"
            if [ -n "$u" ] && [ -n "$t" ]; then
                v="$(awk -v a="$u" -v b="$t" 'BEGIN{printf "%.1f/%.1f GiB", a/1073741824, b/1073741824}')"
            fi
            b="$(cat "$card/device/gpu_busy_percent" 2>/dev/null || true)"
        fi
        p="$(tail -1 "$OUT/power.csv" 2>/dev/null | cut -d, -f2 || true)"
        case "$p" in '' | *[!0-9.]*) p="-" ;; esac
        printf '  [+%ss] таблица: %s/%s | VRAM %s | GPU busy %s%% | %s W\n' \
            "$((SECONDS - t0))" "${rows:-0}" "${EXP:-?}" "$v" "${b:--}" "$p"
    done
}

DC=(docker run --rm --device /dev/dri)
vgid="$(getent group video 2>/dev/null | cut -d: -f3 || true)"
[ -n "$vgid" ] && DC+=(--group-add "$vgid")
rgid="$(getent group render 2>/dev/null | cut -d: -f3 || true)"
[ -n "$rgid" ] && DC+=(--group-add "$rgid")
DC+=(-v /usr/share/vulkan/icd.d:/usr/share/vulkan/icd.d:ro)
DC+=(-v "$(dirname "$MODEL")":/models:ro)
# Кэш Vulkan-шейдеров на хосте: в --rm-контейнере кэш стирается каждый прогон —
# RADV компилирует пайплайны заново (минуты тишины перед первой строкой таблицы).
VK_CACHE="${VK_CACHE:-$HOME/.cache/restrata-vk-shader}"
mkdir -p "$VK_CACHE"
DC+=(-v "$VK_CACHE:/vkcache" -e XDG_CACHE_HOME=/vkcache -e RADV_CACHE_DIR=/vkcache)
BENCH=(--entrypoint /app/llama-bench "$IMAGE")

step "1/4 устройство Vulkan внутри контейнера (дискретная: uma:0)"
docker pull -q "$IMAGE" >/dev/null 2>&1 || echo "INFO: pull пропущен — docker run скачает образ сам"
"${DC[@]}" "${BENCH[@]}" --list-devices 2>&1 | tee "$OUT/devices.txt" ||
    die "llama-bench --list-devices не прошёл — см. вывод выше (ICD/группы/устройство)"
# Дискретная GPU = uma:0 в строке ggml_vulkan (у iGPU uma:1 и shared-память больше —
# по размеру выбирать нельзя, иначе бенч уходит на встройку).
idx="$(grep -E '^ggml_vulkan: [0-9]+ = ' "$OUT/devices.txt" | grep -E 'uma: 0[^0-9]' |
    head -1 | sed -n 's/^ggml_vulkan: \([0-9]\+\) = .*/\1/p')"
if [ -z "$idx" ]; then
    # фолбэк: строк с uma:0 нет — если Vulkan-устройство одно, берём его; иначе стоп
    n="$(grep -cE '^  Vulkan[0-9]+:' "$OUT/devices.txt" || true)"
    if [ "${n:-0}" -eq 1 ]; then
        idx="$(sed -n 's/^  \(Vulkan[0-9]\+\):.*/\1/p' "$OUT/devices.txt" | head -1 | sed 's/Vulkan//')"
    else
        die "не смог выбрать дискретную GPU (нет uma:0, устройств: ${n:-0}) — devices.txt: $OUT/devices.txt"
    fi
fi
DEV="Vulkan$idx"
echo "OK: пинним $DEV (дискретная, uma:0)"

step "2/4 лог питания (приоритет как в ab-prefill: rocm-smi --json, фолбэк sysfs)"
PWR_SRC=""
PWR_SLEEP=1
if j="$(rocm-smi --showuse --showclocks --showpower --showtemp --json 2>/dev/null)" &&
    [ -n "$(json_power_sclk "$j")" ]; then
    PWR_SRC="rocm-json"
    echo "OK: источник rocm-smi --json, пишется $OUT/power.csv (раз в ${PWR_SLEEP} с)"
    {
        echo "epoch_ns,power_W,sclk_MHz"
        while :; do
            j="$(rocm-smi --showuse --showclocks --showpower --showtemp --json 2>/dev/null || true)"
            out="$(json_power_sclk "$j")"
            printf '%s,%s\n' "$(date +%s%N)" "${out:-,}"
            sleep "$PWR_SLEEP"
        done
    } >"$OUT/power.csv" 2>/dev/null &
    PWR=$!
else
    # sysfs: перебираем все карточки, power1_average может отсутствовать (мининговый VBIOS)
    for c in /sys/class/drm/card*; do
        hw="$(ls -d "$c"/device/hwmon/hwmon* 2>/dev/null | while read -r h; do
            [ -f "$h/power1_average" ] && { echo "$h"; break; }
        done)"
        [ -n "$hw" ] && { PWR_SYS="$c"; PWR_HW="$hw"; break; }
    done
    if [ -n "${PWR_HW:-}" ]; then
        PWR_SRC="sysfs"
        PWR_SLEEP=0.1
        echo "OK: источник sysfs $PWR_HW/power1_average, пишется $OUT/power.csv (раз в 100 мс)"
        {
            echo "epoch_ns,power_W,sclk_MHz"
            while :; do
                p="$(cat "$PWR_HW/power1_average" 2>/dev/null || true)"
                w="$(awk -v u="${p:-}" 'BEGIN{if (u != "") printf "%.1f", u / 1e6}')"
                sclk="$(grep '\*' "$PWR_SYS/device/pp_dpm_sclk" 2>/dev/null | head -1 |
                    sed -n 's/.*\([0-9]\+\)Mhz.*/\1/p')"
                printf '%s,%s,%s\n' "$(date +%s%N)" "${w:-}" "${sclk:-}"
                sleep "$PWR_SLEEP"
            done
        } >"$OUT/power.csv" 2>/dev/null &
        PWR=$!
    else
        PWR=""
        echo "WARN: ни rocm-smi JSON, ни sysfs power1_average не работают — лог питания пропущен"
        echo "      (ручная проверка: rocm-smi --showpower --showpower --json | head; ls /sys/class/drm/card*/device/hwmon/hwmon*/)"
        { find /sys/class/drm -maxdepth 4 -name 'power*' 2>/dev/null | head -20; } >"$OUT/sysfs-probe.txt" || true
    fi
fi

step "3/4 llama-bench: pp $PP, tg $TG, r $REPEAT, dev $DEV, ngl $NGL${CPU_MOE:+, n-cpu-moe $CPU_MOE}${BATCH:+, b/ub $BATCH}"
echo "INFO: первая строка — до ~10 минут: загрузка 23 ГБ + компиляция Vulkan-шейдеров (кэш: $VK_CACHE)"
# сколько строк будет в таблице: один ряд на тест (pp-список + tg-список)
EXP=$(( $(awk -F, '{print NF}' <<<"$PP") + $(awk -F, '{print NF}' <<<"$TG") ))
echo "INFO: каждые 10 с — строка прогресса; таблица: 0/$EXP → растёт = тесты идут"
heartbeat & HB=$!
echo "модель: $MODEL"
# -oe убран: это формат для stderr, склейка 2>&1 печатала таблицу дважды.
# -v: без него llama-bench глушит логи llama.cpp (llama_null_log_callback) —
#   с ним видно фактический fit: "offloaded X/Y layers" (колонка ngl в таблице —
#   запрошенное значение ДО fit, она всегда -1 при авто-режиме).
# --progress: отметки benchmark N/M и warmup между тестами.
# KV q8_0: у poly запуск с --kv q8_0 (§9.3) — для честного сравнения.
ARGS=(-m "/models/$(basename "$MODEL")" -p "$PP" -n "$TG" -r "$REPEAT" -dev "$DEV" -o md -v --progress)
ARGS+=(-ctk q8_0 -ctv q8_0)
if [ "$NGL" = auto ]; then
    ARGS+=(-fitt "$FIT_MIB") # auto: common_fit_params подберёт слои и ctx сам
else
    ARGS+=(-ngl "$NGL")
fi
[ -n "$CPU_MOE" ] && ARGS+=(-ncmoe "$CPU_MOE")
[ -n "$BATCH" ] && ARGS+=(-b "$BATCH" -ub "$BATCH")
# Терминал: только полезное (строки таблицы, прогресс, результат fit, ошибки,
# time) — полный лог llama.cpp при -v это тысячи строк «ада»; он целиком
# остаётся в $OUT/llama-bench.txt для разбора.
SHOW='^\| |^build:|benchmark [0-9]|offloaded [0-9]|overridden to|model buffer size|KV buffer size|llama_kv_cache: size|n_ctx |error|fail|GGML_ASSERT|^real |^user |^sys '
{ time "${DC[@]}" "${BENCH[@]}" "${ARGS[@]}"; } 2>&1 |
    tee "$OUT/llama-bench.txt" |
    grep --line-buffered -E "$SHOW"
bench_rc=${PIPESTATUS[0]}
kill "$HB" 2>/dev/null || true
HB=""

step "4/4 сводка"
if [ -n "$PWR" ]; then
    kill "$PWR" 2>/dev/null || true
    PWR=""
fi
if [ -s "$OUT/power.csv" ]; then
    awk -F, -v src="$PWR_SRC" '
        NR > 1 && $2 != "" {
            v = $2 + 0; n++; s += v
            if (v > m) m = v
            if ($3 + 0 > sc) sc = $3 + 0
        }
        END {
            if (n) printf "питание (%s): замеров=%d, среднее=%.1f Вт, макс=%.1f Вт, max sclk=%.0f МГц (лимит BIOS 190 Вт)\n",
                src, n, s / n, m, sc
            else print "питание: строк нет — см. ручную проверку в WARN выше"
        }' "$OUT/power.csv"
fi
cat <<EOF

Эталон strata-poly (INSTALL §9.1 / A/B):
  prefill 344.2 ток/с  (медиана ab-prefill -t5000, --prompt-batch 1024)
  decode   75.0 ток/с  (с MTP-драфтами ~85% acceptance — у llama.cpp их нет)

Ваш прошлый замер Vulkan на этом стеке (08.12.2026, KV q8_0, INSTALL §10.2):
  pp512 113.8 ± 15.2   pp4096 118.3 ± 5.2   tg128 6.62 ± 0.93
  (×2.9 к prefill и ×11 к decode poly; причина — RADV без matrix cores на gfx906)

Оговорки: другой движок и дефолты батча; карта 190 Вт (BIOS); модель 23 ГБ
на 16 ГБ VRAM (poly держит ~5044 экспертов на CPU — llama.cpp тоже вынесет
часть слоёв на CPU, но иначе: --n-cpu-moe слоями / авто-подбор -fitt).

Результаты: $OUT/llama-bench.txt, $OUT/power.csv, $OUT/devices.txt
Следующий шаг: ./manage.sh start
EOF
[ "$bench_rc" -eq 0 ] || exit "$bench_rc"
