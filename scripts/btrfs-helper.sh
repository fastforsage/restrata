#!/usr/bin/env bash
# =============================================================================
# scripts/btrfs-helper.sh — общие функции работы с путями и Btrfs (NOCOW / без сжатия)
#
# Зачем это нужно на Btrfs (Arch / CachyOS / Fedora и др.):
#   1) При монтировании раздела с "-o compress-force=zstd" ядро Linux ИГНОРИРУЕТ
#      "btrfs property set <dir> compression none" (флаг NOCOMPRESS), и веса всё равно
#      жмутся zstd, тратя CPU и замедляя чтение при старте. Единственный флаг,
#      который гарантированно отключает сжатие ДАЖЕ при compress-force — это
#      NODATACOW ("chattr +C") на пустой папке / новом 0-байтовом файле.
#   2) Кроме сжатия, "chattr +C" отключает CoW-фрагментацию при докачке .part и
#      при записи SQLite (conversations.db), а также проверку CRC32C на каждые 4 КБ
#      при первичном чтении 24 ГБ весов в VRAM/RAM (целостность GGUF мы уже проверяем
#      криптографическим SHA-256 при скачивании).
#   3) Обычный "hf download" пишет чанки в ~/.cache/huggingface (на сжатом /home!)
#      или в /tmp (tmpfs в RAM!), а обычный "cp" делает reflink уже сжатых экстентов.
#      Поэтому временные папки (.tmp, .hf-cache) и данные (.strata/data) держатся
#      строго внутри несжатого subvolume /home/admin/models.
# =============================================================================

read_env_var() {
  local key="$1"
  local file="$2"
  if [[ -f "${file}" ]]; then
    awk -F= -v k="${key}" '
      $0 !~ /^[[:space:]]*#/ && $1 == k {
        sub(/^[^=]*=/, "", $0)
        gsub(/^[[:space:]]*["'\'']?|["'\'']?[[:space:]]*$/, "", $0)
        print $0
        exit
      }
    ' "${file}"
  fi
}

expand_tilde() {
  local p="$1"
  if [[ "${p}" == "~" ]]; then
    printf '%s\n' "${HOME}"
  elif [[ "${p}" == "~/"* ]]; then
    printf '%s/%s\n' "${HOME}" "${p#~/}"
  else
    printf '%s\n' "${p}"
  fi
}

resolve_models_dir() {
  local env_file="$1"
  local from_env=""
  from_env="$(read_env_var MODELS_DIR "${env_file}")"
  if [[ -n "${from_env}" ]]; then
    expand_tilde "${from_env}"
    return 0
  fi
  if [[ -d "/home/admin/models" && -w "/home/admin/models" ]]; then
    printf '/home/admin/models\n'
    return 0
  fi
  printf '%s/models\n' "${HOME}"
}

resolve_data_dir() {
  local env_file="$1"
  local models_dir="$2"
  local from_env=""
  from_env="$(read_env_var DATA_DIR "${env_file}")"
  if [[ -n "${from_env}" ]]; then
    expand_tilde "${from_env}"
  else
    printf '%s/.strata/data\n' "${models_dir}"
  fi
}

resolve_configs_dir() {
  local env_file="$1"
  local models_dir="$2"
  local from_env=""
  from_env="$(read_env_var CONFIGS_DIR "${env_file}")"
  if [[ -n "${from_env}" ]]; then
    expand_tilde "${from_env}"
  else
    printf '%s/.strata/configs\n' "${models_dir}"
  fi
}

fs_type_of() {
  stat -f -c '%T' "$1" 2>/dev/null || echo "unknown"
}

mount_opts_of() {
  if command -v findmnt >/dev/null 2>&1; then
    findmnt -n -o OPTIONS --target "$1" 2>/dev/null || true
  fi
}

has_nocow_flag() {
  local target="$1"
  if ! command -v lsattr >/dev/null 2>&1; then
    return 1
  fi
  local attrs
  attrs="$(lsattr -d "${target}" 2>/dev/null | awk '{print $1}' || true)"
  [[ "${attrs}" == *C* ]]
}

prepare_uncompressed_dir() {
  local dir="$1"
  mkdir -p "${dir}"
  if [[ "$(fs_type_of "${dir}")" == "btrfs" ]]; then
    if command -v chattr >/dev/null 2>&1 && ! has_nocow_flag "${dir}"; then
      chattr +C "${dir}" 2>/dev/null || true
    fi
    if command -v btrfs >/dev/null 2>&1; then
      btrfs property set "${dir}" compression none 2>/dev/null || true
    fi
  fi
}

prepare_uncompressed_zero_file() {
  local file="$1"
  local parent
  parent="$(dirname "${file}")"
  prepare_uncompressed_dir "${parent}"
  if [[ ! -s "${file}" ]]; then
    rm -f "${file}"
    touch "${file}"
    if [[ "$(fs_type_of "${file}")" == "btrfs" ]]; then
      if command -v chattr >/dev/null 2>&1; then
        chattr +C "${file}" 2>/dev/null || true
      fi
      if command -v btrfs >/dev/null 2>&1; then
        btrfs property set "${file}" compression none 2>/dev/null || true
      fi
    fi
  fi
}

print_btrfs_diagnostics() {
  local models_dir="$1"
  local data_dir="${2:-}"
  echo "=== Файловая система и защита от сжатия (Btrfs / NOCOW) ==="
  if [[ ! -d "${models_dir}" ]]; then
    echo "  Папка ${models_dir} ещё не создана."
    return 0
  fi

  local fstype opts
  fstype="$(fs_type_of "${models_dir}")"
  opts="$(mount_opts_of "${models_dir}")"
  echo "  Папка моделей : ${models_dir} (ФС: ${fstype})"
  [[ -n "${opts}" ]] && echo "  Опции монтир. : ${opts}"

  if [[ "${fstype}" != "btrfs" ]]; then
    echo "  [OK] Файловая система (${fstype}) не использует прозрачное сжатие Btrfs."
    return 0
  fi

  local prop=""
  if command -v btrfs >/dev/null 2>&1; then
    prop="$(btrfs property get "${models_dir}" compression 2>/dev/null | tr '\n' ' ' || true)"
  fi
  if has_nocow_flag "${models_dir}"; then
    echo "  [OK] На папке ${models_dir} стоит флаг +C (NODATACOW): сжатие, CoW и CRC-накладные расходы отключены на 100%."
  else
    echo "  [!] На папке ${models_dir} НЕТ флага +C (NODATACOW). Свойство btrfs: ${prop:-не задано}."
    if [[ "${opts}" == *compress-force* ]]; then
      echo "  [ВНИМАНИЕ] Раздел смонтирован с compress-force! Без 'chattr +C' ядро Btrfs игнорирует 'compression=none' и всё равно жмёт файлы!"
      echo "             Выполните: chattr +C ${models_dir} (для новых файлов) или ./manage.sh btrfs-fix (для уже скачанных)."
    fi
  fi
  [[ -n "${prop}" ]] && echo "  Свойство Btrfs: ${prop}"

  if [[ -n "${data_dir}" && -d "${data_dir}" ]]; then
    if has_nocow_flag "${data_dir}"; then
      echo "  [OK] Папка данных ${data_dir} также защищена флагом +C (SQLite без CoW-фрагментации)."
    fi
  fi

  shopt -s nullglob
  local ggufs=("${models_dir}"/*.gguf)
  shopt -u nullglob
  if (( ${#ggufs[@]} > 0 )); then
    echo "  Проверка .gguf файлов:"
    local f
    for f in "${ggufs[@]}"; do
      if [[ -L "${f}" ]]; then
        echo "    [!] $(basename "${f}") — это симлинк (-> $(readlink -f "${f}"))! Если цель лежит в ~/.cache на сжатом разделе, файл сжат!"
      elif has_nocow_flag "${f}"; then
        echo "    [OK] $(basename "${f}"): +C (NODATACOW, гарантированно без сжатия)"
      else
        local fprop=""
        command -v btrfs >/dev/null 2>&1 && fprop="$(btrfs property get "${f}" compression 2>/dev/null || true)"
        if [[ "${opts}" == *compress-force* ]]; then
          echo "    [!] $(basename "${f}"): БЕЗ +C при активном compress-force (скорее всего сжат!). Исправить: ./manage.sh btrfs-fix $(basename "${f}")"
        else
          echo "    [i] $(basename "${f}"): без +C (${fprop:-compression по умолчанию}). Для максимума скорости можно переписать с +C: ./manage.sh btrfs-fix $(basename "${f}")"
        fi
      fi
    done
  fi

  if command -v compsize >/dev/null 2>&1; then
    if sudo -n true 2>/dev/null; then
      echo "  Реальные экстенты на диске (compsize):"
      sudo -n compsize "${models_dir}" | sed 's/^/    /' || true
    else
      echo "  Подсказка: проверить реальные экстенты на диске можно командой: sudo compsize ${models_dir}"
    fi
  fi
}

rewrite_file_uncompressed_btrfs() {
  local target="$1"
  if [[ ! -f "${target}" && ! -L "${target}" ]]; then
    echo "[btrfs-fix] Файл не найден: ${target}" >&2
    return 1
  fi
  local dir base orig_bytes free_bytes tmp_out
  dir="$(cd "$(dirname "${target}")" && pwd)"
  base="$(basename "${target}")"
  orig_bytes="$(stat -Lc '%s' "${target}")"
  free_bytes=$(( $(df -Pk "${dir}" | awk 'NR==2 {print $4}') * 1024 ))
  if (( free_bytes < orig_bytes + 1073741824 )); then
    echo "[btrfs-fix] Недостаточно свободного места в ${dir} для безопасной перезаписи без сжатия." >&2
    echo "            Нужно ~$(awk -v b="${orig_bytes}" 'BEGIN{printf "%.1f", b/1073741824 + 1}') GiB, свободно $(awk -v b="${free_bytes}" 'BEGIN{printf "%.1f", b/1073741824}') GiB." >&2
    return 1
  fi

  prepare_uncompressed_dir "${dir}"
  tmp_out="${dir}/.${base}.nocow.tmp"
  rm -f "${tmp_out}"
  prepare_uncompressed_zero_file "${tmp_out}"

  echo "[btrfs-fix] Перезапись ${base} в линейный несжатый +C файл (без reflink сжатых экстентов)..."
  cp --reflink=never "${target}" "${tmp_out}"
  sync "${tmp_out}"

  local new_bytes magic
  new_bytes="$(stat -c '%s' "${tmp_out}")"
  magic="$(head -c 4 "${tmp_out}" || true)"
  if [[ "${new_bytes}" != "${orig_bytes}" || "${magic}" != "GGUF" ]]; then
    echo "[btrfs-fix] ОШИБКА проверки временного файла (${new_bytes} vs ${orig_bytes}, magic=${magic})! Оригинал не затронут." >&2
    rm -f "${tmp_out}"
    return 1
  fi

  mv -f "${tmp_out}" "${dir}/${base}"
  echo "[btrfs-fix] Готово: ${dir}/${base} теперь полностью без сжатия и без CoW (+C)!"
}
