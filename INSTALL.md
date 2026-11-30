# Подробная инструкция по установке и настройке `restrata-gfx906`

Руководство рассчитано на связку **1× AMD Instinct MI50 (16 ГБ HBM2) + 32 ГБ системной RAM** с моделью **`Ornith-1.5-35B-A3B-APEX-MTP-I-Quality` (23.7 ГБ, все 256 экспертов + встроенный MTP)** для агентского кодинга на русском языке **без единого чтения весов с диска**.

---

## Содержание
1. [Как распределяется память (почему диск не трогается)](#1-как-распределяется-память-почему-диск-не-трогается)
2. [Требования к хосту перед установкой](#2-требования-к-хосту-перед-установкой)
3. [Способ А: Автоматическая установка «в одну команду» (`install.sh`)](#3-способ-а-автоматическая-установка-в-одну-команду-installsh)
4. [Способ Б: Пошаговая ручная установка](#4-способ-б-пошаговая-ручная-установка)
5. [Управление сервисом и проверка отсутствия чтений с диска (`manage.sh`)](#5-управление-сервисом-и-проверка-отсутствия-чтений-с-диска-managesh)
6. [Подключение кодинг-агентов (Roo Code, Kilo Code, Cline, Claude Code, OpenCode, Aider)](#6-подключение-кодинг-агентов-roo-code-kilo-code-cline-claude-code-opencode-aider)
7. [Переключение на другие модели](#7-переключение-на-другие-модели)
8. [Решение частых проблем](#8-решение-частых-проблем)

---

## 1. Как распределяется память (почему диск не трогается)

Движок `strata-poly` внутри `fastforsage/restrata-gfx906:latest` делит веса `Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf` (23.7 ГБ) без дублирования между GPU и ОЗУ:

- **В 16 ГБ HBM2 на MI50**:
  - ~4.4 ГБ — dense-слои, буферы и KV-кэш на **128K токенов** в формате `q8_0`;
  - ~11.4 ГБ — самые часто используемые эксперты (53% всех экспертов модели), отбираемые по профилю `expert-profile.txt`.
- **В 32 ГБ системной RAM**:
  - ~10.2 ГБ — оставшиеся 47% экспертов, жёстко запертые в оперативной памяти через `mlock()` (`--lock-experts` + `ulimits.memlock: -1`);
  - до 4 ГБ — кэш нескольких параллельных диалогов/субагентов (`STRATA_CONV_CACHE_MIB=4096`);
  - ~4.5 ГБ — сама Linux, Docker и Python-сервер.
- **На SSD/NVMe во время ответов**: **0 Б/с** — ядро ОС не имеет права вытеснить залоченные страницы модели обратно на диск.

---

## 2. Требования к хосту перед установкой

На самом хосте **не нужно ставить ROCm userspace или Python-библиотеки** — всё уже упаковано внутри Docker-образа. На хосте нужны только:

1. **Linux с загруженным ядерным драйвером `amdgpu`** (устройства `/dev/kfd` и `/dev/dri/renderD*` должны существовать):
   ```bash
   ls -l /dev/kfd /dev/dri/
   ```
2. **Docker Engine + плагин Docker Compose v2**:
   ```bash
   docker --version
   docker compose version
   ```
   *(Если ваш пользователь ещё не в группе `docker`: `sudo usermod -aG docker $USER && newgrp docker`.)*
3. **Свободное место на диске**: минимум **35–40 ГБ** (~23.7 ГБ под `.gguf` + ~10 ГБ под Docker-образ ROCm).
4. **Свободная оперативная память перед стартом**: желательно **≥ 15–16 ГБ свободной RAM** (`free -h`).

---

## 3. Способ А: Автоматическая установка «в одну команду» (`install.sh`)

Клонируйте репозиторий на сервер с MI50 и запустите `./install.sh`:

```bash
git clone https://github.com/fastforsage/restrata.git
cd restrata
chmod +x install.sh manage.sh scripts/download-model.sh

./install.sh
```

### Полезные опции `install.sh`
```bash
# Если скорость с huggingface.co низкая — качать через зеркало:
HF_ENDPOINT=https://hf-mirror.com ./install.sh

# Хранить веса и кэш на отдельном NVMe-диске (например /mnt/nvme/strata):
./install.sh --base-dir /mnt/nvme/strata

# Сразу поставить другую модель (nail / kat / tiel / ornith-compact):
./install.sh --preset nail
```

Скрипт сам проверит `/dev/kfd` и ОЗУ, создаст папки и `.env`, докачает `Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf` с проверкой SHA-256, стянет `fastforsage/restrata-gfx906:latest`, запустит контейнер, дождётся загрузки весов в память и выполнит тестовый запрос на русском языке.

---

## 4. Способ Б: Пошаговая ручная установка

Если вы предпочитаете выполнять каждый шаг вручную:

```bash
# 1. Клонируем репозиторий
git clone https://github.com/fastforsage/restrata.git
cd restrata

# 2. Создаём рабочие директории и файл .env
mkdir -p ~/strata/gguf ~/strata/data ~/strata/configs
cp .env.example .env

# Прописываем полные пути в .env (без символа ~):
cat >> .env <<EOF
MODELS_DIR=${HOME}/strata/gguf
DATA_DIR=${HOME}/strata/data
CONFIGS_DIR=${HOME}/strata/configs
EOF

# 3. Скачиваем модель Ornith-1.5 APEX-MTP-I-Quality (23.7 ГБ) с докачкой и проверкой SHA-256
./scripts/download-model.sh --preset ornith

# 4. Скачиваем готовый образ с Docker Hub и поднимаем сервер
docker compose --env-file .env -f docker-compose.run.yml pull
docker compose --env-file .env -f docker-compose.run.yml up -d

# 5. Смотрим прогресс извлечения токенизатора и загрузки весов
docker compose --env-file .env -f docker-compose.run.yml logs -f
```

Когда в логе появится `ready for requests`, нажмите `Ctrl+C` и проверьте:
```bash
curl http://127.0.0.1:8085/health
```

---

## 5. Управление сервисом и проверка отсутствия чтений с диска (`manage.sh`)

Для повседневной работы используйте скрипт `./manage.sh`:

```bash
./manage.sh status       # статус контейнера, /health, занятая VRAM на MI50 и VmLck в RAM
./manage.sh test         # тестовая генерация кода на русском + замер ток/с
./manage.sh disk-check   # замер чтения с диска ДО и ПОСЛЕ ответа модели (должно быть 0 КиБ!)
./manage.sh logs         # просмотр логов в реальном времени
./manage.sh restart      # перезапуск после правки .env
./manage.sh stop         # плавная остановка с сохранением профиля горячих экспертов
./manage.sh pull         # обновление образа fastforsage/restrata-gfx906:latest
```

### Что вы увидите в `./manage.sh status` и `./manage.sh disk-check`
- `card0: VRAM ~15.2 / 16.00 GiB` — карта заполнена плотными весами, KV-кэшем и самыми востребованными экспертами;
- `VmLck: ~10600000 kB` (~10.2 GiB) — остаток экспертов намертво заперт в оперативной памяти;
- `Итог замера диска за время генерации: прочитано 0 КиБ` — подтверждение того, что SSD во время работы не используется.

*(Совет: после первых 10–20 реальных задач в вашем проекте движок накопит статистику активации экспертов под ваш стек в `~/strata/data/packs/.../expert-profile.txt`. После одного перезапуска `./manage.sh restart` самые частые для вашего кода эксперты переедут прямо в HBM2-память MI50.)*

---

## 6. Подключение кодинг-агентов (Roo Code, Kilo Code, Cline, Claude Code, OpenCode, Aider)

Пусть IP машины с MI50 — `<IP_СЕРВЕРА>` (или `127.0.0.1`, если IDE запущена на том же ПК), порт — `8085`.

### Важная настройка для `Ornith-1.5` (убирает длинные раздумья и фиксирует русский язык)
В поле **Custom Instructions / System Prompt** вашего агента (или в `AGENTS.md` / `CLAUDE.md` в корне проекта) добавьте:
```text
Общайся и пиши пояснения на русском языке.
В блоке размышлений (<think>) формулируй план предельно сжато (2–4 коротких пункта без повторов) и сразу переходи к вызову инструментов или правке кода.
```

---

### 6.1. Roo Code / Kilo Code / Cline (расширения VS Code)
- **API Provider**: `OpenAI Compatible`
- **Base URL**: `http://<IP_СЕРВЕРА>:8085/v1`
- **API Key**: `none` *(или значение `STRATA_API_TOKEN` из `.env`, если задавали его)*
- **Model ID**: `ornith-1.5-35b-a3b-apex-mtp-i-quality` *(подойдёт любое имя — сервер отдаёт его в `GET /v1/models`)*
- **Context Window**: `131072`
- **Temperature**: `0.6` *(рекомендуемая температура для агентского кодинга на `qwen35moe`)*

---

### 6.2. Claude Code CLI (нативный Anthropic API без прокси!)
Сервер PolyStrata внутри `restrata` из коробки поддерживает протокол Anthropic `/v1/messages`:
```bash
export ANTHROPIC_BASE_URL="http://<IP_СЕРВЕРА>:8085"
export ANTHROPIC_API_KEY="restrata-local"
claude
```

---

### 6.3. OpenCode (`~/.config/opencode/opencode.json` или `./opencode.json`)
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

---

### 6.4. Aider
```bash
OPENAI_API_BASE="http://<IP_СЕРВЕРА>:8085/v1" \
OPENAI_API_KEY="none" \
aider --model openai/ornith-1.5-35b-a3b-apex-mtp-i-quality --temperature 0.6
```

---

## 7. Переключение на другие модели

Скрипт `./manage.sh` позволяет в одну команду докачать другой проверенный пресет (все 256 экспертов + MTP) или переключиться на уже лежащий в `~/strata/gguf` файл:

```bash
# Посмотреть скачанные модели и текущую активную:
./manage.sh models

# Скачать (если ещё нет) и переключиться на Nail-Qwen3.6-35B-A3B-MTP UD-Q4_K_XL (22.9 ГБ):
./manage.sh switch nail

# Скачать и переключиться на KAT-Coder-V2.5-Dev APEX-MTP-I-Balanced (26.2 ГБ):
./manage.sh switch kat

# Скачать и переключиться на Tiel-Coder-35B-A3B-MTP UD-Q4_K_XL (22.7 ГБ):
./manage.sh switch tiel

# Вернуться обратно на Ornith-1.5 APEX-MTP-I-Quality (23.7 ГБ):
./manage.sh switch ornith
```

---

## 8. Решение частых проблем

### 1) На старте в логах не хватает памяти под `--lock-experts` или срабатывает OOM
- Проверьте `free -h`: если на хосте запущены браузеры/тяжёлые сервисы и свободно меньше 13–14 ГБ ОЗУ, уменьшите в `.env` кэш диалогов:
  ```env
  STRATA_CONV_CACHE_MIB=1024
  ```
  (или `0`), затем выполните `./manage.sh restart`.

### 2) Медленно качает веса с Hugging Face или обрывается соединение
- Скрипт `scripts/download-model.sh` поддерживает автоматическую докачку с места обрыва (`curl -C -`) — просто запустите команду повторно, или укажите зеркало:
  ```bash
  HF_ENDPOINT=https://hf-mirror.com ./scripts/download-model.sh --preset ornith
  ```

### 3) В системе есть встроенное видеоядро AMD помимо MI50
- Посмотрите список карт (`ls -l /sys/class/drm/card*/device/mem_info_vram_total`) и укажите в `.env` нужный индекс `HIP_VISIBLE_DEVICES=0` (или `1`), после чего выполните `./manage.sh restart`.

### 4) Добавили вторую карту MI50 (2× 16 ГБ = 32 ГБ HBM2)
- Раскомментируйте в `.env`:
  ```env
  HIP_VISIBLE_DEVICES=0,1
  STRATA_GPUS=0,1
  ```
  и выполните `./manage.sh restart` — вся модель `Ornith-1.5` (23.7 ГБ) вместе со 128K контекстом целиком поместится в HBM2 двух карт без участия CPU.
