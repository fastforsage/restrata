#!/usr/bin/env bash
# Кривая оборотов турбины MI50 по температуре GPU (запускается на ХОСТЕ, не в контейнере).
#
#   sudo ./gpu-fan-curve.sh                      # передний план, посмотреть вывод
#   sudo STRATA_GPU_FAN_CURVE='40:30,55:45,65:65,75:85,82:100' ./gpu-fan-curve.sh
#
# Кривая: список "температура_°C:процент_оборотов" через запятую, линейная интерполяция
# между точками. Выход из строя (kill -9) оставляет ручной режим — вернуть авто:
#   ./manage.sh fan-gpu auto
# Корректное завершение (SIGTERM/SIGINT/systemctl stop) само возвращает авто-кривую VBIOS.
set -euo pipefail

SYSFS_ROOT="${STRATA_SYSFS:-/sys}"
CURVE="${STRATA_GPU_FAN_CURVE:-40:30,55:45,65:65,75:85,82:100}"
POLL_S="${STRATA_GPU_FAN_POLL_S:-5}"
FAIL_LIMIT="${STRATA_GPU_FAN_FAIL_LIMIT:-12}"   # подряд неудачных чтений -> авто и выход

TEMPS=(); PWMS=()
IFS=',' read -ra __pts <<< "${CURVE}"
for __pt in "${__pts[@]}"; do
  __t="${__pt%%:*}"; __p="${__pt##*:}"
  if ! [[ "${__t}" =~ ^[0-9]+$ && "${__p}" =~ ^[0-9]+$ ]]; then
    echo "gpu-fan-curve: кривая = 't1:p1,t2:p2,...', получено '${CURVE}'" >&2
    exit 1
  fi
  TEMPS+=("${__t}"); PWMS+=("${__p}")
done
if [[ "${#TEMPS[@]}" -lt 2 ]]; then
  echo "gpu-fan-curve: нужно минимум 2 точки кривой" >&2
  exit 1
fi

list_gpu_hwmons() {
  for __card in "${SYSFS_ROOT}"/class/drm/card*; do
    [[ -d "${__card}/device/hwmon" ]] || continue
    for __hw in "${__card}"/device/hwmon/hwmon*; do
      [[ -d "${__hw}" ]] && echo "${__hw}"
    done
  done 2>/dev/null || true
}

# кусочно-линейная интерполяция кривой по целочисленной температуре
pct_for() {
  local __t="$1" __n=${#TEMPS[@]} __i
  if (( __t <= ${TEMPS[0]} )); then echo "${PWMS[0]}"; return; fi
  if (( __t >= ${TEMPS[__n-1]} )); then echo "${PWMS[__n-1]}"; return; fi
  for ((__i=0; __i<__n-1; __i++)); do
    if (( __t >= ${TEMPS[__i]} && __t < ${TEMPS[__i+1]} )); then
      local __span=$(( ${TEMPS[__i+1]} - ${TEMPS[__i]} ))
      local __dp=$(( ${PWMS[__i+1]} - ${PWMS[__i]} ))
      echo $(( ${PWMS[__i]} + __dp * (__t - ${TEMPS[__i]}) / __span ))
      return
    fi
  done
  echo "${PWMS[__n-1]}"
}

__restored=0
restore_auto() {
  [[ "${__restored}" -eq 1 ]] && return
  __restored=1
  local __hw
  for __hw in $(list_gpu_hwmons); do
    [[ -e "${__hw}/pwm1_enable" ]] && echo 2 > "${__hw}/pwm1_enable" 2>/dev/null || true
  done
  echo "gpu-fan-curve: авто-кривая VBIOS возвращена" >&2
}
trap restore_auto EXIT INT TERM

echo "gpu-fan-curve: кривая ${CURVE}, опрос ${POLL_S}s (Ctrl+C / systemctl stop вернёт авто)"
__fails=0
while true; do
  __any=0
  for __hw in $(list_gpu_hwmons); do
    [[ -e "${__hw}/pwm1" ]] || continue
    __t="$(cat "${__hw}/temp1_input" 2>/dev/null || true)"
    if [[ -z "${__t}" ]]; then
      __fails=$((__fails + 1)); continue
    fi
    __fails=0
    __tc=$(( __t / 1000 ))
    __pct="$(pct_for "${__tc}")"
    __pwm=$(( __pct * 255 / 100 ))
    echo 1 > "${__hw}/pwm1_enable" 2>/dev/null || true
    echo "${__pwm}" > "${__hw}/pwm1" 2>/dev/null || {
      echo "gpu-fan-curve: ${__hw} отверг запись pwm (VBIOS без fan-таблицы?) — выхожу" >&2
      exit 1
    }
    echo "$(date '+%H:%M:%S') ${__hw##*/}: ${__tc}°C -> ${__pct}% (pwm ${__pwm})"
    __any=1
  done
  if [[ "${__fails}" -ge "${FAIL_LIMIT}" ]]; then
    echo "gpu-fan-curve: температура недоступна ${__fails} опросов подряд — fail-safe: авто и выход" >&2
    exit 1
  fi
  sleep "${POLL_S}"
done
