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
# Переменные: MODEL, IMAGE, PP, TG, REPEAT, NGL (auto|число), CPU_MOE (напр. 24),
#             BATCH (напр. 1024), OUT (каталог результатов)
set -u

MODEL="${MODEL:-/home/admin/models/Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf}"
IMAGE="${IMAGE:-ghcr.io/ggml-org/llama.cpp:full-vulkan}"
PP="${PP:-512,4096}"
TG="${TG:-128}"
REPEAT="${REPEAT:-3}"
NGL="${NGL:-auto}"
CPU_MOE="${CPU_MOE:-}"
BATCH="${BATCH:-}"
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

step "1/4 устройство Vulkan внутри контейнера (RADV должно увидеть gfx906)"
docker pull -q "$IMAGE" >/dev/null 2>&1 || echo "INFO: pull пропущен — docker run скачает образ сам"
"${DC[@]}" "${BENCH[@]}" --list-devices 2>&1 | tee "$OUT/devices.txt" ||
    die "llama-bench --list-devices не прошёл — см. вывод выше (ICD/группы/устройство)"

step "2/4 лог питания 10 Гц (дисциплина bc250: sclk/power под нагрузкой)"
if command -v rocm-smi >/dev/null; then
    hdr="$(rocm-smi --showpower --showclocks --csv 2>/dev/null | sed -n 1p)"
    {
        echo "epoch_ns${hdr:+,$hdr}"
        while :; do
            printf '%s' "$(date +%s%N)"
            row="$(rocm-smi --showpower --showclocks --csv 2>/dev/null | sed -n 2p)"
            [ -n "$row" ] && printf ',%s' "$row"
            printf '\n'
            sleep 0.1
        done
    } >"$OUT/power-10hz.csv" 2>/dev/null &
    PWR=$!
    trap '[ -n "${PWR:-}" ] && kill "$PWR" 2>/dev/null' EXIT
    echo "OK: пишется $OUT/power-10hz.csv"
else
    PWR=""
    echo "WARN: rocm-smi не найден — лог питания пропущен"
fi

step "3/4 llama-bench: pp $PP, tg $TG, r $REPEAT, ngl $NGL${CPU_MOE:+, n-cpu-moe $CPU_MOE}${BATCH:+, b/ub $BATCH}"
ARGS=(-m "/models/$(basename "$MODEL")" -p "$PP" -n "$TG" -r "$REPEAT" -ngl "$NGL" -o md -oe md)
[ "$NGL" = auto ] && ARGS+=(-fitt 1024)
[ -n "$CPU_MOE" ] && ARGS+=(-ncmoe "$CPU_MOE")
[ -n "$BATCH" ] && ARGS+=(-b "$BATCH" -ub "$BATCH")
{ time "${DC[@]}" "${BENCH[@]}" "${ARGS[@]}"; } 2>&1 | tee "$OUT/llama-bench.txt"
bench_rc=${PIPESTATUS[0]}

step "4/4 сводка"
if [ -n "${PWR:-}" ]; then
    kill "$PWR" 2>/dev/null || true
    PWR=""
    trap - EXIT
    awk -F, '
        NR == 1 { for (i = 1; i <= NF; i++) if ($i ~ /POWER/) p = i; next }
        p {
            v = $p; gsub(/[^0-9.]/, "", v)
            if (v + 0 > 0) { n++; s += v; if (v + 0 > m) m = v + 0 }
        }
        END {
            if (n) printf "питание: замеров=%d, среднее=%.1f Вт, макс=%.1f Вт (BIOS-лимит 190)\n", n, s / n, m
            else   print "питание: данных нет (проверьте rocm-smi --showpower вручную)"
        }' "$OUT/power-10hz.csv"
fi
cat <<EOF

Эталон strata-poly (INSTALL §9.1 / A/B):
  prefill 344.2 ток/с  (медиана ab-prefill -t5000, --prompt-batch 1024)
  decode   75.0 ток/с  (с MTP-драфтами ~85% acceptance — у llama.cpp их нет)

Оговорки: другой движок и дефолты батча; карта 190 Вт (BIOS); модель ~20+ ГБ
на 16 ГБ VRAM (poly держит ~5044 экспертов на CPU — их llama.cpp тоже вынесет
на CPU, но иначе: --n-cpu-moe слоями).

Результаты: $OUT/llama-bench.txt, $OUT/power-10hz.csv, $OUT/devices.txt
Следующий шаг: ./manage.sh start
EOF
[ "$bench_rc" -eq 0 ] || exit "$bench_rc"
