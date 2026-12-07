#!/usr/bin/env bash
# diag-rocblas.sh — диагностика цепочки §9.7 (таблица решений rocBLAS для poly).
#
# Проверяет по порядку: свежесть образа -> env контейнера -> файл таблицы ->
# патч в бинарнике -> ЛОГ ДВИЖКА.
#
# ВАЖНО: stderr движка уходит в файл /data/strata.log (server.py: stderr=self.log),
# а НЕ в `docker logs restrata` — grep по docker logs всегда пуст и ничего не
# доказывает. Тот же файл читают manage.sh и ab-prefill.sh.
#
# Запуск: ./diag-rocblas.sh          (после одного запроса в панели — см. шаг 5)
set -u

CONTAINER="${CONTAINER:-restrata}"
IMAGE="${IMAGE:-fastforsage/restrata-gfx906:latest}"
LOG="${LOG:-/data/strata.log}"

step() { printf '\n=== %s\n' "$*"; }

step "1/5 образ: контейнер против свежего тега"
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

step "2/5 env контейнера (.env → compose → контейнер)"
docker exec "$CONTAINER" sh -c '
    v="$(printenv STRATA_ROCBLAS_TUNING || true)"
    if [ -n "$v" ]; then echo "OK: STRATA_ROCBLAS_TUNING=$v"; else echo "FAIL: STRATA_ROCBLAS_TUNING не задан"; fi
    v="$(printenv STRATA_ROCBLAS_VERBOSE || true)"
    if [ -n "$v" ]; then echo "OK: STRATA_ROCBLAS_VERBOSE=$v"; else echo "FAIL: STRATA_ROCBLAS_VERBOSE не задан (диагностика форм выключена)"; fi'

step "3/5 файл таблицы внутри контейнера"
docker exec "$CONTAINER" sh -c '
    f="${STRATA_ROCBLAS_TUNING:-}"
    [ -n "$f" ] || { echo "FAIL: путь пуст"; exit 0; }
    if [ -r "$f" ]; then
        echo "OK: $f, $(grep -cv "^[[:space:]]*#" "$f" || true) строк (включая header)"
        grep -v "^[[:space:]]*#" "$f" | head -4
    else
        echo "FAIL: не читается: $f"
    fi'

step "4/5 бинарник содержит патч poly-rocblas-gemm"
docker exec "$CONTAINER" sh -c '
    b=/usr/local/bin/restrata
    n="$(grep -a -c "rocBLAS tuning" "$b" 2>/dev/null || true)"
    if [ "${n:-0}" -gt 0 ] 2>/dev/null; then
        echo "OK: $b содержит строки патча ($n)"
    else
        echo "FAIL: в $b нет rocBLAS tuning-строк — старый образ или патч не применился"
    fi'

step "5/5 лог движка: $LOG (stderr движка — сюда, НЕ в docker logs)"
echo "-- последний старт движка:"
docker exec "$CONTAINER" sh -c "grep -a 'engine started' '$LOG' 2>/dev/null | tail -1 || true"
[ -n "$(docker exec "$CONTAINER" sh -c "grep -a 'engine started' '$LOG' 2>/dev/null || true")" ] \
    || echo "(маркера старта нет — лог пуст или движок ещё не поднимался)"

echo "-- rocBLAS-строки:"
roc="$(docker exec "$CONTAINER" sh -c "grep -a rocBLAS '$LOG' 2>/dev/null | tail -40" || true)"
if [ -n "$roc" ]; then
    printf '%s\n' "$roc"
else
    echo "(пусто)"
    cat <<'EOF'

Интерпретация пустого результата:
  * шаги 1–4 OK, а rocBLAS-строк нет → обёртки НЕ вызывались. Строка ленивая:
    она печатается на ПЕРВОМ f32-GEMM через обёртку. Сделайте ОДИН запрос
    в панели и запустите скрипт снова.
  * и после запроса пусто → на этой модели/конфиге активные сайты мертвы:
    dsa_attend / idx_score_batch — только GLM5-next; kv-ветка :5208/:5217 —
    только при STRATA_HIP_PREFILL_FP32>=1; :3561 — F32/BF16-веса и n_out>256;
    :3565 — groups>1. Квантованные линии идут мимо обёрток (mmq/native_mmvq).
  * есть "N rows (M with a solution)" → таблица грузится; ищите
    "no solution for ..." (нужен STRATA_ROCBLAS_VERBOSE=1) и
    "summary: tuned=... misses=..." (печётся при остановке движка).
EOF
fi

step "итог"
echo "Полный грейп вручную: docker exec $CONTAINER grep -a rocBLAS $LOG | tail -40"
echo "Дерево разбора: INSTALL.md §9.7 («Если дельта нулевая»)."
