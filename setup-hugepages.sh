#!/usr/bin/env bash
# setup-hugepages.sh — выделить пул huge pages и перезапустить движок, чтобы арена
# экспертов мапилась из пула (MAP_HUGETLB), а не mlock'ом поверх.
#
# Пул ядро выделяет из СВОБОДНОЙ памяти в момент записи sysctl, поэтому порядок
# критичен: stop (mlock отдан) → drop_caches (кэш модели ~24 ГБ мешает) →
# compaction (mlock фрагментировал память) → запись nr_hugepages → контроль →
# start → проверка, что движок пул действительно занял. Проверено 03.12.2026:
# без drop_caches+compact после одного только stop ядро выделяло 869 из 6144.
#
# Использование (из корня репо; один раз попросит пароль sudo):
#   ./setup-hugepages.sh              # 6144 × 2 МиБ = 12 ГиБ, полный цикл
#   ./setup-hugepages.sh --pages N    # другой размер пула
#   ./setup-hugepages.sh --no-start   # только выделить пул, движок не трогать
#   ./setup-hugepages.sh --force      # продолжить, даже если пул выделен не до конца
#
# Откат: echo vm.nr_hugepages=0 | sudo tee /etc/sysctl.d/99-strata.conf && sudo sysctl --system
set -euo pipefail

PAGES=6144          # 6144 × 2 МиБ = 12 ГиБ — покрывает арену экспертов (~10.6 ГБ) с запасом
NO_START=0
FORCE=0
RETRIES=3

usage() { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 0; }

while [ $# -gt 0 ]; do
  case "$1" in
    --pages) PAGES="${2:?}"; shift 2 ;;
    --pages*) PAGES="${1#--pages=}"; shift ;;
    --no-start) NO_START=1; shift ;;
    --force) FORCE=1; shift ;;
    -h|--help) usage ;;
    *) echo "неизвестный аргумент: $1 (см. --help)" >&2; exit 2 ;;
  esac
done
case "$PAGES" in ''|*[!0-9]*) echo "--pages должен быть числом: '$PAGES'" >&2; exit 2 ;; esac
[ "$PAGES" -gt 0 ] || { echo "--pages должен быть > 0" >&2; exit 2; }

cd "$(dirname "$0")"
[ -x ./manage.sh ] || { echo "запускайте из корня репо (нет ./manage.sh)" >&2; exit 1; }

hp_total() { awk '/^HugePages_Total:/{print $2}' /proc/meminfo; }
hp_free()  { awk '/^HugePages_Free:/{print $2}' /proc/meminfo; }
step() { printf '\n=== %s ===\n' "$1"; }

step "1/6 остановка контейнера (mlock отдан)"
./manage.sh stop

step "2/6 освобождение памяти (кэш модели + фрагментация)"
sync
sudo sh -c 'echo 3 > /proc/sys/vm/drop_caches'
sudo sh -c 'echo 1 > /proc/sys/vm/compact_memory'
free -h | sed 's/^/  /'

step "3/6 выделение пула: vm.nr_hugepages=$PAGES ($((PAGES * 2)) МиБ)"
echo "vm.nr_hugepages=$PAGES" | sudo tee /etc/sysctl.d/99-strata.conf >/dev/null
sudo sysctl -w "vm.nr_hugepages=$PAGES" >/dev/null

attempt=1
while [ "$(hp_total)" -lt "$PAGES" ] && [ "$attempt" -le "$RETRIES" ]; do
  echo "  выделено $(hp_total) из $PAGES — compaction + повтор (попытка $attempt/$RETRIES)"
  sudo sh -c 'echo 1 > /proc/sys/vm/compact_memory' || true
  sudo sysctl -w "vm.nr_hugepages=$PAGES" >/dev/null
  attempt=$((attempt + 1))
done

TOTAL="$(hp_total)"
if [ "$TOTAL" -lt "$PAGES" ]; then
  echo "ВНИМАНИЕ: выделено только $TOTAL из $PAGES страниц." >&2
  free -h | sed 's/^/  /' >&2
  if [ "$FORCE" != 1 ]; then
    echo "Пул выделен не полностью — движок MAP_HUGETLB не сможет его использовать (all-or-nothing)." >&2
    echo "Вставьте вывод free -h (или повторите с --force)." >&2
    exit 1
  fi
  echo "--force: продолжаю с $TOTAL страницами — ожидаемо, что движок пул не возьмёт" >&2
else
  echo "  OK: HugePages_Total=$TOTAL"
fi

if [ "$NO_START" = 1 ]; then
  step "4/6 --no-start: стоп на этой точке"
  grep HugePages_ /proc/meminfo | sed 's/^/  /'
  exit 0
fi

step "4/6 запуск контейнера"
./manage.sh start

step "5/6 ожидание health (после drop_caches модель грузится с диска — до ~15 мин)"
PORT="$(awk -F= '$1=="STRATA_API_PORT"{print $2; exit}' .env 2>/dev/null || true)"
PORT="${PORT:-8085}"
ok=0
for _ in $(seq 1 180); do
  if curl -fsS -m 2 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then ok=1; break; fi
  sleep 5
done
if [ "$ok" != 1 ]; then
  echo "health не поднялся за 15 минут — ./manage.sh logs" >&2
  exit 1
fi
echo "  health OK"

step "6/6 проверка, что движок пул занял"
TOTAL="$(hp_total)"
FREE="$(hp_free)"
echo "  HugePages_Total=$TOTAL HugePages_Free=$FREE (занято: $((TOTAL - FREE)) стр. = $(( (TOTAL - FREE) * 2 )) МиБ)"
LOG="$(docker exec restrata sh -c 'grep -ai hugetlb /data/strata.log 2>/dev/null | tail -5' 2>/dev/null || true)"
if [ -n "$LOG" ]; then echo "$LOG" | sed 's/^/  лог: /'; fi

if echo "$LOG" | grep -qi 'MAP_HUGETLB unavailable'; then
  echo "ИТОГ: движок сообщил об отказе пула (см. лог выше: needed N — сравните с $TOTAL)." >&2
  exit 1
fi
if [ $((TOTAL - FREE)) -lt 256 ]; then
  echo "ИТОГ: пул выделен (Total=$TOTAL), но движок его НЕ занял (Free=$FREE)." >&2
  echo "  Для strata-poly это ожидаемо: его сборка не вызывает MAP_HUGETLB (путь pinned.cu" >&2
  echo "  задействует только движок strata) — пул для restrata пустой резерв 12 ГиБ," >&2
  echo "  а кэш модели make_room при этом дропает каждый старт (холодные старты)." >&2
  echo "  Откат: echo vm.nr_hugepages=0 | sudo tee /etc/sysctl.d/99-strata.conf && sudo sysctl --system" >&2
  echo "  Подробный вердикт: ./hugepages-diag.sh" >&2
  exit 1
fi
echo "ИТОГ: пул выделен и занят ареной ($(( (TOTAL - FREE) * 2 )) МиБ из пула)."
echo "Замер: ./ab-prefill.sh --only baseline -t5000  (сравнивать с 307.7 от 03.12 09:51)"
