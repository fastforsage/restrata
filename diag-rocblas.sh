#!/usr/bin/env bash
# diag-rocblas.sh — диагностика цепочки §9.7 (таблица решений rocBLAS для poly).
#
# Проверяет по порядку: свежесть образа -> env контейнера -> файл таблицы ->
# патч и строки #47 в бинарнике -> env ПРОЦЕССА движка -> лог движка ->
# был ли запрос -> какие F32/BF16-линии есть в модели (решают достижимость
# сайтов :3561/:3565).
#
# ВАЖНО: stderr движка уходит в файл /data/strata.log (server.py: stderr=self.log),
# а НЕ в `docker logs restrata` — grep по docker logs всегда пуст и ничего не
# доказывает. Тот же файл читают manage.sh и ab-prefill.sh.
#
# Запуск: ./diag-rocblas.sh          (лучше — после одного запроса в панели)
set -u

CONTAINER="${CONTAINER:-restrata}"
IMAGE="${IMAGE:-fastforsage/restrata-gfx906:latest}"
LOG="${LOG:-/data/strata.log}"

step() { printf '\n=== %s\n' "$*"; }

step "1/9 образ: контейнер против свежего тега"
if ! docker inspect "$CONTAINER" >/dev/null 2>&1; then
    echo "FAIL: контейнер $CONTAINER не найден — ./manage.sh start"
    exit 1
fi
cid="$(docker inspect -f '{{.Image}}' "$CONTAINER")"
iid="$(docker inspect -f '{{.Id}}' "$IMAGE" 2>/dev/null || echo none)"
echo "контейнер: $cid"
echo "$IMAGE: $iid"
if [ "$cid" = "$iid" ]; then
    echo "OK: работает свежий $IMAGE"
else
    echo "FAIL: контейнер на старом образе → ./manage.sh pull && ./manage.sh restart"
fi
docker inspect -f 'статус: {{.State.Status}}, старт: {{.State.StartedAt}}' "$CONTAINER"

step "2/9 env контейнера (.env → compose → контейнер)"
docker exec "$CONTAINER" sh -c '
    v="$(printenv STRATA_ROCBLAS_TUNING || true)"
    if [ -n "$v" ]; then echo "OK: STRATA_ROCBLAS_TUNING=$v"; else echo "FAIL: STRATA_ROCBLAS_TUNING не задан"; fi
    v="$(printenv STRATA_ROCBLAS_VERBOSE || true)"
    if [ -n "$v" ]; then echo "OK: STRATA_ROCBLAS_VERBOSE=$v"; else echo "FAIL: STRATA_ROCBLAS_VERBOSE не задан"; fi
    v="$(printenv STRATA_HIP_PREFILL_FP32 || true)"
    echo "INFO: STRATA_HIP_PREFILL_FP32=${v:-<не задан, compose даёт 0>} (kv-сайты :5209/:5218 живы только при 1)"'

step "3/9 файл таблицы внутри контейнера"
docker exec "$CONTAINER" sh -c '
    f="${STRATA_ROCBLAS_TUNING:-}"
    [ -n "$f" ] || { echo "FAIL: путь пуст"; exit 0; }
    if [ -r "$f" ]; then
        echo "OK: $f, $(grep -cv "^[[:space:]]*#" "$f" || true) строк (включая header)"
        grep -v "^[[:space:]]*#" "$f" | head -4
    else
        echo "FAIL: не читается: $f"
    fi'

step "4/9 бинарник: патч §9.7 и строки диагностики #47"
docker exec "$CONTAINER" sh -c '
    b=/usr/local/bin/restrata
    n="$(grep -a -c "rocBLAS tuning" "$b" 2>/dev/null || true)"
    v="$(grep -a -c "no solution for" "$b" 2>/dev/null || true)"
    s="$(grep -a -c "tuning summary" "$b" 2>/dev/null || true)"
    if [ "${n:-0}" -gt 0 ] 2>/dev/null; then
        echo "OK: патч poly-rocblas-gemm в $b (строк: $n)"
    else
        echo "FAIL: rocBLAS tuning-строк в $b нет — патч не применился"
    fi
    if [ "${v:-0}" -gt 0 ] 2>/dev/null && [ "${s:-0}" -gt 0 ] 2>/dev/null; then
        echo "OK: строки #47 в бинарнике (no solution: $v, summary: $s)"
    else
        echo "FAIL: строк #47 нет (no solution: $v, summary: $s) — образ старее #47 → ./manage.sh pull && ./manage.sh restart"
    fi'

step "5/9 env именно ПРОЦЕССА движка (не только контейнера)"
docker exec "$CONTAINER" sh -c '
    found=""
    for d in /proc/[0-9]*; do
        cmd="$(tr "\0" " " < "$d/cmdline" 2>/dev/null || true)"
        case "$cmd" in
        *"strata-poly --serve"*)
            found=1
            echo "pid=${d#/proc/}"
            envblk="$(tr "\0" "\n" < "$d/environ" 2>/dev/null || true)"
            if printf "%s\n" "$envblk" | grep -q "^STRATA_ROCBLAS_TUNING="; then
                printf "%s\n" "$envblk" | grep "^STRATA_ROCBLAS_" | sed "s/^/OK: /"
            else
                echo "FAIL: STRATA_ROCBLAS_* нет в окружении движка"
            fi
            break
            ;;
        esac
    done
    [ -n "$found" ] || echo "FAIL: процесс strata-poly --serve не найден — движок не запущен"'

step "6/9 лог движка: $LOG (stderr движка — сюда, НЕ в docker logs)"
echo "-- последний старт движка:"
docker exec "$CONTAINER" sh -c "grep -a 'engine started' '$LOG' 2>/dev/null | tail -1 || true"
echo "-- rocBLAS-строки:"
roc="$(docker exec "$CONTAINER" sh -c "grep -a rocBLAS '$LOG' 2>/dev/null | tail -40" || true)"
if [ -n "$roc" ]; then
    printf '%s\n' "$roc"
else
    echo "(пусто)"
fi

step "7/9 был ли запрос после старта движка"
prompts="$(docker exec "$CONTAINER" sh -c "grep -a 'strata serve: prompt' '$LOG' 2>/dev/null | tail -3" || true)"
if [ -n "$prompts" ]; then
    printf '%s\n' "$prompts"
    echo "OK: строки запросов есть (последние 3). Если они старше старт-строки п.6 — сделайте ОДИН свежий запрос и повторите скрипт."
else
    echo "INFO: строк запросов нет — запрос после старта движка ещё не делали: один запрос в панели → повторить скрипт."
fi

step "8/9 F32/BF16-тензоры модели — достижимы ли сайты :3561/:3565"
echo "Важны только F32 и BF16: квантованные (Q*/I*) и F16 линии идут в mmq/mmvq — мимо gemm_f32."
docker exec -i "$CONTAINER" /workspace/.venv/bin/python - <<'PY'
import pathlib
import re
import sys

sys.path.insert(0, "/workspace/terminal/tools")
try:
    from gguf_reader import GGUFFile
except Exception as exc:  # noqa: BLE001
    print("FAIL: gguf_reader недоступен:", exc)
    raise SystemExit(0)


def usable(p: pathlib.Path) -> bool:
    low = p.name.lower()
    if "mmproj" in low or "draft" in low:
        return False
    m = re.search(r"-(\d{5})-of-(\d{5})\.gguf\Z", low)
    return not (m and int(m.group(1)) != 1)


cands = []
for p in sorted(pathlib.Path("/models").rglob("*.gguf")) if pathlib.Path("/models").is_dir() else []:
    if usable(p):
        cands.append(p)
if not cands:
    print("FAIL: /models/**/*.gguf не найден")
    raise SystemExit(0)
p = cands[0]
try:
    f = GGUFFile(p)
except Exception as exc:  # noqa: BLE001
    print("FAIL: парс GGUF не удался:", p, exc)
    raise SystemExit(0)
print("модель:", p.name)
print("типы тензоров:", f.by_type())
mat = [t for t in f.tensors if t.type_name in ("F32", "BF16") and len(t.shape) >= 2]
big = [t for t in mat if max(t.shape) > 256]
print(f"F32/BF16-матриц: {len(mat)}, из них max(dim)>256: {len(big)}")
for t in big[:20]:
    print("  ", t.type_name, t.name, t.shape)
if not big:
    print("=> ни одной F32/BF16-матрицы >256: сайты :3561/:3565 на этой модели НЕДОСТИЖИМЫ")
PY

step "9/9 дерево интерпретации"
cat <<'EOF'
* п.6 (rocBLAS-строки) есть -> таблица грузится; ищите "no solution for ...",
  "solution N for ..." и "summary: tuned=... misses=..." (печётся при остановке движка).
* п.6 пусто, п.7 подтверждает запрос, п.8: big=0 -> все линии квантованы,
  :3561/:3565 мертвы; dsa/idx (:3851/:3858/:3903) — только GLM5-next;
  остаётся kv (:5209/:5218): живёт только при STRATA_HIP_PREFILL_FP32=1
  (п.2). Тогда: выставить =1 в .env, restart, ОДИН запрос, скрипт -> список
  фактических форм -> ./poly-tune.sh --case ... -> замер ab-prefill.
* п.6 пусто, п.7: запроса не было -> сделать запрос и повторить скрипт.
* всё OK, запрос был, big>0, а строк нет -> присылать вывод: разбираем дальше.
* Если ни один сайт не достижим и PREFILL_FP32=1 не планируется — это и есть
  честный вывод §9.7 для квантованных моделей (фиксится в INSTALL).
EOF

printf '\nПолный грейп: docker exec %s grep -a rocBLAS %s | tail -40\n' "$CONTAINER" "$LOG"
