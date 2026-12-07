#!/usr/bin/env bash
# bench-vulkan.sh — llama.cpp + Vulkan (RADV) против strata-poly: чистый замер скорости.
#
# Зачем: §9.7 доказал, что f32-сайты poly на квантованной Ornith недостижимы, а decode
# гибридный (10 496 экспертов: ~5452 в VRAM, ~5044 считаются на CPU — INSTALL, раздел
# про expert-profile). Референс — akandr/bc250: там та же семья моделей (qwen3.5-35b-a3b)
# гоняется llama.cpp+Vulkan; llama.cpp умеет нашу архитектуру (LLM_ARCH_QWEN35MOE).
# Дисциплина замера по bc250: llama-bench (медианы -r) + лог питания 10 Гц.
#
# ЧЕСТНОСТЬ СРАВНЕНИЯ (читать до запуска):
#   * decode poly идёт с MTP-драфтами (drafts accepted ~85%) — у llama.cpp их, скорее
#     всего, нет; decode сравниваем с оговоркой. Prefill сравнивается честно.
#   * это другой движок со своими дефолтами (-b 2048, -ub 512): меряем стек как есть;
#     BATCH=1024 добавит -b/-ub 1024 для приближения к §9.3.
#   * лимит питания 190 Вт (BIOS): если на pp пики упираются в ~190 — потолок даёт BIOS;
#     если ~150 — дело в раскладке экспертов/переносах. Смотрит лог power-10hz.csv.
#
# Порядок:
#   1) ./manage.sh stop          # restrata держит VRAM — бенчу нужна вся карта
#   2) ./bench-vulkan.sh
#   3) ./manage.sh start
#
# Переменные: MODEL, IMAGE, PP, TG, REPEAT, NGL (auto|число слоёв), CPU_MOE (напр. 24),
#             BATCH (напр. 1024), FIT_MIB (запас при auto, по умолч. 1024), OUT (каталог)
#
# Тонкости llama-bench (из исходника tools/llama-bench/llama-bench.cpp):
#   * -ngl принимает только числа/ранги ("10-30+5"); "auto" — ошибка парсера.
#     Значение auto реализовано через -fitt: common_fit_params сам подбирает число
#     слоёв и n_ctx под память устройства с запасом. Поэтому при NGL=auto флаг -ngl
#     НЕ передаётся вообще.
#   * -dev: имя устройства ggml ("Vulkan0"...); на риге их два (MI50 + iGPU Ryzen) —
#     пинним самое большое по VRAM, иначе layer-split утащит слои на iGPU.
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

step "0/4 преflight"
command -v docker >/dev/null || die "docker не найден"
[ -f "$MODEL" ] || die "модель не найдена: $MODEL (запуск: MODEL=/путь/к.gguf ./bench-vulkan.sh)"
ls /usr/share/vulkan/icd.d/*.json >/dev/null 2>&1 ||
    die "Vulkan ICD не найден — нужен RADV (sudo apt install mesa-vulkan-drivers; ls /usr/share/vulkan/icd.d/)"
[ -e /dev/dri ] || die "/dev/dri отсутствует"
if docker ps --format '{{.Names}}' | grep -qx restrata; then
    die "контейнер restrata запущен и держит VRAM — сначала ./manage.sh stop (после бенча: ./manage.sh start)"
fi
echo "OK: модель ($(du -h "$MODEL" | cut -f1)), ICD на месте, /dev/dri есть, restrata остановлен"

mkdir -p "$OUT"

DC=(docker run --rm --device /dev/dri)
vgid="$(getent group video 2>/dev/null | cut -d: -f3 || true)"
[ -n "$vgid" ] && DC+=(--group-add "$vgid")
rgid="$(getent group render 2>/dev/null | cut -d: -f3 || true)"
[ -n "$rgid" ] && DC+=(--group-add "$rgid")
DC+=(-v /usr/share/vulkan/icd.d:/usr/share/vulkan/icd.d:ro)
DC+=(-v "$(dirname "$MODEL")":/models:ro)
BENCH=(--entrypoint /app/llama-bench "$IMAGE")

step "1/4 устройство Vulkan внутри контейнера (нужен RADV с наибольшим VRAM)"
docker pull -q "$IMAGE" >/dev/null 2>&1 || echo "INFO: pull пропущен — docker run скачает образ сам"
"${DC[@]}" "${BENCH[@]}" --list-devices 2>&1 | tee "$OUT/devices.txt" ||
    die "llama-bench --list-devices не прошёл — см. вывод выше (ICD/группы/устройство)"
# самое большое Vulkan-устройство по VRAM (на риге: MI50 16 ГБ против iGPU Ryzen)
DEV="$(sed -n 's/.*\(Vulkan[0-9]\+\):.*(\([0-9]\+\) MiB.*/\1 \2/p' "$OUT/devices.txt" |
    sort -k2 -rn | head -1 | cut -d' ' -f1)"
[ -n "$DEV" ] || die "не удалось выделить Vulkan-устройство из devices.txt"
echo "OK: пинним $DEV (самый большой VRAM)"

step "2/4 лог питания 10 Гц из sysfs (дисциплина bc250; источник — как в панели)"
GPU_SYS=""
for c in /sys/class/drm/card*; do
    [ -f "$c/device/mem_info_vram_total" ] || continue
    v="$(cat "$c/device/mem_info_vram_total" 2>/dev/null || echo 0)"
    if [ "${v:-0}" -gt 8000000000 ] 2>/dev/null; then GPU_SYS="$c"; break; fi
done
PWR=""
if [ -n "$GPU_SYS" ] && ls "$GPU_SYS"/device/hwmon/hwmon*/power1_average >/dev/null 2>&1; then
    HW="$(ls -d "$GPU_SYS"/device/hwmon/hwmon* | head -1)"
    cap0="$(cat "$HW/power1_cap" 2>/dev/null || true)"
    echo "OK: $GPU_SYS, hwmon=$(basename "$HW"), лимит=${cap0:-?} мкВт, пишется $OUT/power-10hz.csv"
    {
        echo "epoch_ns,power_uW,cap_uW,sclk"
        while :; do
            p="$(cat "$HW/power1_average" 2>/dev/null || true)"
            cap="$(cat "$HW/power1_cap" 2>/dev/null || true)"
            sclk="$(grep '\*' "$GPU_SYS/device/pp_dpm_sclk" 2>/dev/null | head -1 | awk '{print $2}')"
            printf '%s,%s,%s,%s\n' "$(date +%s%N)" "${p:-}" "${cap:-}" "${sclk:-}"
            sleep 0.1
        done
    } >"$OUT/power-10hz.csv" 2>/dev/null &
    PWR=$!
else
    echo "WARN: sysfs-мощность не найдена ($GPU_SYS) — пробую rocm-smi в сыром виде"
    {
        while :; do
            printf '%s\t' "$(date +%s%N)"
            rocm-smi --showpower 2>&1 | tr '\n' '|'
            printf '\n'
            sleep 0.1
        done
    } >"$OUT/power-10hz.raw" 2>/dev/null &
    PWR=$!
fi
trap '[ -n "${PWR:-}" ] && kill "$PWR" 2>/dev/null' EXIT

step "3/4 llama-bench: pp $PP, tg $TG, r $REPEAT, dev $DEV, ngl $NGL${CPU_MOE:+, n-cpu-moe $CPU_MOE}${BATCH:+, b/ub $BATCH}"
ARGS=(-m "/models/$(basename "$MODEL")" -p "$PP" -n "$TG" -r "$REPEAT" -dev "$DEV" -o md -oe md)
if [ "$NGL" = auto ]; then
    ARGS+=(-fitt "$FIT_MIB") # auto: common_fit_params подберёт слои и ctx сам
else
    ARGS+=(-ngl "$NGL")
fi
[ -n "$CPU_MOE" ] && ARGS+=(-ncmoe "$CPU_MOE")
[ -n "$BATCH" ] && ARGS+=(-b "$BATCH" -ub "$BATCH")
{ time "${DC[@]}" "${BENCH[@]}" "${ARGS[@]}"; } 2>&1 | tee "$OUT/llama-bench.txt"
bench_rc=${PIPESTATUS[0]}

step "4/4 сводка"
if [ -n "$PWR" ]; then
    kill "$PWR" 2>/dev/null || true
    PWR=""
    trap - EXIT
fi
if [ -s "$OUT/power-10hz.csv" ]; then
    awk -F, '
        NR > 1 && $2 != "" {
            v = $2 + 0; n++; s += v
            if (v > m) m = v
            if ($3 + 0 > 0) cap = $3 + 0
        }
        END {
            if (n) printf "питание: замеров=%d, среднее=%.1f Вт, макс=%.1f Вт, лимит=%.0f Вт (BIOS 190)\n",
                n, s / n / 1e6, m / 1e6, cap / 1e6
            else print "питание: строк нет — проверьте cat /sys/class/drm/card*/device/hwmon/hwmon*/power1_average"
        }' "$OUT/power-10hz.csv"
elif [ -s "$OUT/power-10hz.raw" ]; then
    echo "питание: сырой лог $OUT/power-10hz.raw (грепать 'Power')"
fi
cat <<EOF

Эталон strata-poly (INSTALL §9.1 / A/B):
  prefill 344.2 ток/с  (медиана ab-prefill -t5000, --prompt-batch 1024)
  decode   75.0 ток/с  (с MTP-драфтами ~85% acceptance — у llama.cpp их нет)

Оговорки: другой движок и дефолты батча; карта 190 Вт (BIOS); модель 23 ГБ
на 16 ГБ VRAM (poly держит ~5044 экспертов на CPU — llama.cpp тоже вынесет
часть слоёв на CPU, но иначе: --n-cpu-moe слоями / авто-подбор -fitt).

Результаты: $OUT/llama-bench.txt, $OUT/power-10hz.csv|raw, $OUT/devices.txt
Следующий шаг: ./manage.sh start
EOF
[ "$bench_rc" -eq 0 ] || exit "$bench_rc"
