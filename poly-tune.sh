#!/usr/bin/env bash
# poly-tune.sh — §9.7 фаза A: калибровка rocBLAS-решений strata-poly на этом GPU.
# Тюнер лежит в образе (/usr/local/bin/tune_rocblas_poly): печатает гейт-статистику
# (сколько решений на форме и какой gain против дефолтного ядра) и пишет таблицу
# STRATA_POLY_ROCBLAS_TUNING_V1. Во время калибровки НЕ шлите запросы движку.
# Аргументы уходят тюнеру: --case T,N,M,N,K / --rows 256,1024 / --min-gain 1.15
set -euo pipefail

OUT="${POLY_TUNING_OUT:-/data/rocblas-poly-tuning.txt}"
NAME="$(basename "$OUT")"
log()  { printf '[poly-tune] %s\n' "$*"; }
die()  { printf '[poly-tune] ОШИБКА: %s\n' "$*" >&2; exit 1; }

command -v docker >/dev/null || die "нет docker"
docker inspect -f '{{.State.Running}}' restrata 2>/dev/null | grep -q true \
  || die "контейнер restrata не запущен — ./manage.sh start"
docker exec restrata test -x /usr/local/bin/tune_rocblas_poly \
  || die "нет tune_rocblas_poly в запущенном контейнере — образ опубликован позже его старта: docker pull fastforsage/restrata-gfx906:latest && ./manage.sh restart"

log "калибровка (GPU должен простаивать, запросы не шлить)"
log "тюнер: tune_rocblas_poly --tuning-out $OUT $*"
if ! docker exec restrata tune_rocblas_poly --tuning-out "$OUT" "$@"; then
  die "тюнер упал (см. вывод выше); при OOM уменьшите --rows"
fi

if docker cp "restrata:$OUT" "./$NAME" 2>/dev/null; then
  log "таблица: ./$NAME"
else
  log "таблица осталась в контейнере: $OUT"
fi
log "гейт: строки case/best/keep_default выше; gain >= 1.15 на формах = §9.7 даёт, всё ~1.0 = не даёт"
log "включить: echo 'STRATA_ROCBLAS_TUNING=$OUT' >> .env && ./manage.sh restart (таблица уже в /data контейнера)"
