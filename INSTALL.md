# Подробная инструкция по установке и настройке `restrata-gfx906`

Руководство рассчитано на связку **1× AMD Instinct MI50 (16 ГБ HBM2) + 32 ГБ системной RAM** с моделью **`Ornith-1.5-35B-A3B-APEX-MTP-I-Quality` (23.7 ГБ, все 256 экспертов + встроенный MTP)** и хранением весов в отдельном **Btrfs subvolume `/home/admin/models`** без влияния сжатия и CoW на CPU/скорость.

---

## Содержание
1. [Как распределяется память и почему важен `chattr +C` на Btrfs](#1-как-распределяется-память-и-почему-важен-chattr-c-на-btrfs)
2. [Подготовка Btrfs subvolume `/home/admin/models`](#2-подготовка-btrfs-subvolume-homeadminmodels)
3. [Способ А: Автоматическая установка «в одну команду» (`install.sh`)](#3-способ-а-автоматическая-установка-в-одну-команду-installsh)
4. [Способ Б: Пошаговая ручная установка](#4-способ-б-пошаговая-ручная-установка)
5. [Управление сервисом и проверка Btrfs / диска (`manage.sh`)](#5-управление-сервисом-и-проверка-btrfs--диска-managesh)
6. [Подключение кодинг-агентов (Roo Code, Kilo Code, Cline, Claude Code, OpenCode, Aider)](#6-подключение-кодинг-агентов-roo-code-kilo-code-cline-claude-code-opencode-aider)
7. [Переключение на другие модели](#7-переключение-на-другие-модели)
8. [Решение частых проблем](#8-решение-частых-проблем)

---

## 1. Как распределяется память и почему важен `chattr +C` на Btrfs

### Память во время генерации (0 Б/с чтений с диска)
- **В 16 ГБ HBM2 на MI50**: ~4.4 ГБ dense-слоёв и KV-кэша (**128K `q8_0`**) + **~11.4 ГБ** самых частых экспертов (53% модели).
- **В 32 ГБ системной RAM**: **~10.2 ГБ** оставшихся экспертов, запертых через `mlock()` (`--lock-experts`), + до 4 ГБ кэша диалогов (`STRATA_CONV_CACHE_MIB=4096`).

### Три подводных камня Btrfs, которые закрывают скрипты `restrata`
1. **`compress-force=zstd` в `/etc/fstab` игнорирует `btrfs property set ... compression none`!**
   В ядре Linux (`inode_need_compress`) опция монтирования `compress-force` имеет приоритет выше `BTRFS_INODE_NOCOMPRESS` (`compression none`). Единственный атрибут, который **всегда** отключает сжатие Btrfs (даже при `compress-force`), а заодно убирает CoW-фрагментацию и расход CPU на проверку CRC32C каждых 4 КБ при чтении 24 ГБ весов и при записи SQLite (`conversations.db`) — это **`chattr +C` (`NODATACOW`)** на пустой папке до создания файлов.
2. **`hf download` по умолчанию качает в `~/.cache/huggingface` (на сжатом `/home`!) или `/tmp` (`tmpfs` в RAM).**
   Поэтому `scripts/download-model.sh` по умолчанию стримит модель через `curl` **напрямую в `/home/admin/models/<model>.gguf.part`** с заранее выставленным `+C`, а все временные и служебные папки (`.tmp`, `.strata/data`, `.strata/configs`) живут строго внутри несжатого subvolume `/home/admin/models`.
3. **Обычный `cp` / `mv` со сжатого `/home/admin` переносит уже сжатые экстенты (reflink).**
   Если вы когда-либо скачали `.gguf` в другую папку на Btrfs, переносите его только через `cp --reflink=never` или используйте `./manage.sh btrfs-fix`.

---

## 2. Подготовка Btrfs subvolume `/home/admin/models`

Если вы уже создали subvolume `/home/admin/models`, **пока он ещё пустой**, обязательно добавьте `chattr +C` (скрипт `./install.sh` тоже сделает это сам):

```bash
# Если subvolume ещё не создан:
sudo btrfs subvolume create /home/admin/models
sudo chown admin:admin /home/admin/models

# Отключаем сжатие, CoW и CRC-накладные расходы на все будущие файлы и подпапки:
chattr +C /home/admin/models
sudo btrfs property set /home/admin/models compression none

# Проверяем (в выводе lsattr должна быть буква 'C'):
lsattr -d /home/admin/models
```

---

## 3. Способ А: Автоматическая установка «в одну команду» (`install.sh`)

```bash
git clone https://github.com/fastforsage/restrata.git
cd restrata
chmod +x install.sh manage.sh scripts/download-model.sh

./install.sh
```

Скрипт автоматически обнаружит `/home/admin/models`, выставит `+C` и `compression=none` на него и на `/home/admin/models/.strata/{data,configs}`, скачает `Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf` напрямую без дублей в `~/.cache`, сверит SHA-256, поднимет `fastforsage/restrata-gfx906:latest` и прогонит тест.

```bash
# При низкой скорости с huggingface.co можно указать зеркало:
HF_ENDPOINT=https://hf-mirror.com ./install.sh
```

---

## 4. Способ Б: Пошаговая ручная установка

```bash
# 1. Клонируем репозиторий
git clone https://github.com/fastforsage/restrata.git
cd restrata

# 2. Готовим рабочие подпапки внутри несжатого subvolume /home/admin/models
chattr +C /home/admin/models
mkdir -p /home/admin/models/.strata/data /home/admin/models/.strata/configs /home/admin/models/.tmp
cp .env.example .env

# 3. Скачиваем Ornith-1.5 APEX-MTP-I-Quality (23.7 ГБ) напрямую в /home/admin/models
./scripts/download-model.sh --preset ornith --dir /home/admin/models

# 4. Запускаем контейнер
docker compose --env-file .env -f docker-compose.run.yml pull
docker compose --env-file .env -f docker-compose.run.yml up -d

# 5. Смотрим прогресс загрузки весов в VRAM + RAM
docker compose --env-file .env -f docker-compose.run.yml logs -f
```

---

## 5. Управление сервисом и проверка Btrfs / диска (`manage.sh`)

```bash
./manage.sh status       # статус контейнера, /health, VRAM карты, VmLck в RAM и флаги Btrfs (+C)
./manage.sh btrfs-check  # проверка +C, compression=none и реального сжатия экстентов (compsize)
./manage.sh btrfs-fix    # если .gguf был скопирован со сжатием — переписать его линейно без сжатия
./manage.sh disk-check   # замер чтения с диска ДО и ПОСЛЕ ответа модели (должно быть 0 КиБ!)
./manage.sh test         # тестовая генерация кода на русском + замер ток/с
./manage.sh logs         # просмотр логов в реальном времени
./manage.sh restart      # перезапуск после правки .env
./manage.sh stop         # плавная остановка с сохранением expert-profile.txt
```

Проверить на уровне самой Btrfs, что все экстенты лежат как `none` (`100%`), можно также утилитой `compsize`:
```bash
sudo compsize /home/admin/models
```
В колонке `Type` будет только `TOTAL 100%` / `none 100%` (ни одного экстента `zstd`).

---

## 6. Подключение кодинг-агентов (Roo Code, Kilo Code, Cline, Claude Code, OpenCode, Aider)

Пусть IP машины с MI50 — `<IP_СЕРВЕРА>` (или `127.0.0.1`), порт — `8085`.

### Системная инструкция для `Ornith-1.5` (добавьте в Custom Instructions / `CLAUDE.md`)
```text
Общайся и пиши пояснения на русском языке.
В блоке размышлений (<think>) формулируй план предельно сжато (2–4 коротких пункта без повторов) и сразу переходи к вызову инструментов или правке кода.
```

### 6.1. Roo Code / Kilo Code / Cline (расширения VS Code)
- **API Provider**: `OpenAI Compatible`
- **Base URL**: `http://<IP_СЕРВЕРА>:8085/v1`
- **API Key**: `none`
- **Model ID**: `ornith-1.5-35b-a3b-apex-mtp-i-quality`
- **Context Window**: `131072`, **Temperature**: `0.6`

### 6.2. Claude Code CLI (нативный Anthropic API `/v1/messages`)
```bash
export ANTHROPIC_BASE_URL="http://<IP_СЕРВЕРА>:8085"
export ANTHROPIC_API_KEY="restrata-local"
claude
```

### 6.3. OpenCode (`~/.config/opencode/opencode.json`)
```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "restrata": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "Restrata MI50",
      "options": {
        "baseURL": "http://127.0.0.1:8085/v1",
        "apiKey": "none"
      },
      "models": {
        "ornith-1.5-35b-a3b-apex-mtp-i-quality": {
          "name": "Ornith 1.5 35B APEX-I-Quality (MI50)",
          "limit": {
            "context": 131072,
            "output": 16384
          }
        }
      }
    }
  },
  "model": "restrata/ornith-1.5-35b-a3b-apex-mtp-i-quality"
}
```

### 6.4. Aider
```bash
OPENAI_API_BASE="http://<IP_СЕРВЕРА>:8085/v1" \
OPENAI_API_KEY="none" \
aider --model openai/ornith-1.5-35b-a3b-apex-mtp-i-quality --temperature 0.6
```

---

## 7. Переключение на другие модели

```bash
./manage.sh models        # список скачанных .gguf в /home/admin/models
./manage.sh switch nail   # Nail-Qwen3.6-35B-A3B-MTP UD-Q4_K_XL (22.9 ГБ)
./manage.sh switch kat    # KAT-Coder-V2.5-Dev APEX-MTP-I-Balanced (26.2 ГБ)
./manage.sh switch tiel   # Tiel-Coder-35B-A3B-MTP UD-Q4_K_XL (22.7 ГБ)
./manage.sh switch ornith # обратно на Ornith-1.5 APEX-MTP-I-Quality (23.7 ГБ)
```

---

## 8. Решение частых проблем

1. **Мало свободной ОЗУ на старте (`< 13 ГБ`)** — уменьшите в `.env` `STRATA_CONV_CACHE_MIB=1024` и выполните `./manage.sh restart`.
2. **Уже скопировали `.gguf` в `/home/admin/models` до `chattr +C`, и `sudo compsize /home/admin/models` показывает `zstd`** — выполните `./manage.sh btrfs-fix` (скрипт перепишет файл через `cp --reflink=never` в новый несжатый `+C` inode).
3. **Медленно качает с Hugging Face** — запустите с `HF_ENDPOINT=https://hf-mirror.com ./scripts/download-model.sh --preset ornith`.
