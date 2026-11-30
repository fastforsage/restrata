# Подробная инструкция по установке и настройке `restrata-gfx906`

Руководство рассчитано на связку **1× AMD Instinct MI50 (16 ГБ HBM2) + 32 ГБ системной RAM** с моделью **`Ornith-1.5-35B-A3B-APEX-MTP-I-Quality` (23.7 ГБ, все 256 экспертов + встроенный MTP)** и хранением весов в отдельном **Btrfs subvolume `/home/admin/models`** — без влияния сжатия и CoW на CPU и скорость.

---

## Содержание
1. [Как распределится память и почему важен `chattr +C` на Btrfs](#1-как-распределится-память-и-почему-важен-chattr-c-на-btrfs)
2. [Требования к хосту](#2-требования-к-хосту)
3. [Подготовка Btrfs subvolume `/home/admin/models`](#3-подготовка-btrfs-subvolume-homeadminmodels)
4. [Способ А: автоматическая установка «в одну команду» (`install.sh`)](#4-способ-а-автоматическая-установка-в-одну-команду-installsh)
5. [Способ Б: пошаговая ручная установка](#5-способ-б-пошаговая-ручная-установка)
6. [Проверка после установки](#6-проверка-после-установки)
7. [Подключение кодинг-агентов (Roo Code, Kilo Code, Cline, Claude Code, OpenCode, Aider)](#7-подключение-кодинг-агентов-roo-code-kilo-code-cline-claude-code-opencode-aider)
8. [Переключение на другие модели](#8-переключение-на-другие-модели)
9. [Тюнинг производительности gfx906](#9-тюнинг-производительности-gfx906)
10. [Обновление системы](#10-обновление-системы)
11. [Решение частых проблем](#11-решение-частых-проблем)

---

## 1. Как распределится память и почему важен `chattr +C` на Btrfs

### Память во время генерации (0 Б/с чтений с диска)
- **В 16 ГБ HBM2 на MI50**: ~4.4 ГБ dense-слоёв и KV-кэша (**128K токенов, `q8_0`**) + **~11.4 ГБ** самых частых экспертов (53% модели).
- **В 32 ГБ системной RAM**: **~10.2 ГБ** оставшихся экспертов, запертых через `mlock()` (`STRATA_EXTRA_ARGS=--lock-experts`), + до 4 ГБ кэша диалогов/субагентов (`STRATA_CONV_CACHE_MIB=4096`).
- **На SSD/NVMe во время ответа**: **0 Б/с** — ядро не вправе вытеснить залоченные страницы на диск. После 10–20 реальных задач движок сохранит профиль активаций `expert-profile.txt` и при следующем `./manage.sh restart` переместит именно *ваши* горячие эксперты в HBM2.

### Три подводных камня Btrfs, которые закрывают скрипты `restrata`
1. **`compress-force=zstd` в `/etc/fstab` игнорирует `btrfs property set ... compression none`!**
   В ядре Linux (`inode_need_compress`) опция монтирования `compress-force` проверяется **раньше** флага `BTRFS_INODE_NOCOMPRESS`. Единственный атрибут, который **всегда** отключает сжатие Btrfs (даже при `compress-force`), а заодно убирает CoW-фрагментацию при докачке `.part` и при записи SQLite (`conversations.db`) и расход CPU на проверку CRC32C каждых 4 КБ при заливе 24 ГБ весов в VRAM/RAM — это **`chattr +C` (`NODATACOW`)**, выставленный на **пустую папку до записи файлов**.
2. **`hf download` по умолчанию качает в `~/.cache/huggingface` (на сжатом `/home`!) или в `/tmp` (tmpfs в RAM)** — плюс создаст полную вторую копию файла при переносе в `/models`.
   Поэтому `scripts/download-model.sh` по умолчанию стримит модель через `curl` **напрямую** в `/home/admin/models/<model>.gguf.part` с заранее выставленным `+C` и атомарным `mv` в конце, а служебные папки (`.tmp`, `.strata/data`, `.strata/configs`) живут строго внутри несжатого subvolume.
3. **Обычный `cp` / `mv` со сжатого `/home/admin` переносит уже сжатые экстенты (reflink)** — «расжать» их задним числом нельзя, только переписать. Переносите `.gguf` через `cp --reflink=never` или используйте `./manage.sh btrfs-fix`.

---

## 2. Требования к хосту

ROCm userspace и Python на хосте **не нужны** — всё упаковано в Docker-образ `fastforsage/restrata-gfx906:latest`. Нужно только:

1. **Ядерный драйвер `amdgpu`** (устройства `/dev/kfd` и `/dev/dri/renderD*`):
   ```bash
   ls -l /dev/kfd /dev/dri/
   ```
2. **Docker Engine + плагин Docker Compose v2**:
   ```bash
   docker --version && docker compose version
   ```
   *(Если пользователь ещё не в группе docker: `sudo usermod -aG docker $USER && newgrp docker`.)*
3. **Свободное место на диске: ~40 ГБ** (~23.7 ГБ `.gguf` + ~10 ГБ Docker-образ ROCm).
4. **Свободная RAM перед стартом: желательно ≥ 15–16 ГБ** (`free -h`) под `mlock()` экспертов.
5. Один из поддерживаемых `.gguf` (скачается автоматически): пресеты `ornith` (23.7 ГБ, по умолчанию), `nail` (22.9 ГБ), `kat` (26.2 ГБ), `tiel` (22.7 ГБ), `ornith-compact` (17.4 ГБ) — все с 256/256 экспертами и MTP.

---

## 3. Подготовка Btrfs subvolume `/home/admin/models`

> Если subvolume уже создан (как у вас), пропустите создание и выполните **только `chattr +C`** — лучше на ещё пустую папку. `./install.sh` в любом случае проверит и доделает это сам.

```bash
# 1. Создаём subvolume (если ещё нет):
sudo btrfs subvolume create /home/admin/models
sudo chown admin:admin /home/admin/models

# 2. ГЛАВНОЕ: отключаем сжатие, CoW и CRC-накладные расходы для всех будущих файлов и подпапок.
#    Порядок важен: chattr +C работает только на пустой папке/файле нулевой длины!
chattr +C /home/admin/models
sudo btrfs property set /home/admin/models compression none

# 3. Проверяем: в выводе lsattr должна быть буква 'C':
lsattr -d /home/admin/models
#    ---------------C--- /home/admin/models

# 4. (Опционально) убедиться, что раздел не смонтирован с compress-force:
findmnt -no OPTIONS /home   # не должно быть слова compress-force (иначе +C тем более обязателен!)
```

---

## 4. Способ А: автоматическая установка «в одну команду» (`install.sh`)

```bash
git clone https://github.com/fastforsage/restrata.git
cd restrata
chmod +x install.sh manage.sh scripts/*.sh

./install.sh
```

Что скрипт делает по шагам:
1. Проверяет `/dev/kfd` + `/dev/dri`, Docker/Compose v2, объём ОЗУ;
2. Находит `/home/admin/models` (или `~/models`), выставляет на него и на `.strata/{data,configs,.tmp}` флаги `+C` + `compression=none`, показывает диагностику Btrfs;
3. Создаёт `.env` из `.env.example` с вашими абсолютными путями;
4. Скачивает `Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf` **напрямую в subvolume** (докачка при обрыве, проверка размера и SHA-256);
5. Скачивает образ, запускает контейнер, ждёт `/health` → `loaded: true` и выполняет контрольный запрос на русском.

### Опции
```bash
# Зеркало Hugging Face при низкой скорости:
HF_ENDPOINT=https://hf-mirror.com ./install.sh

# Другая модель из пресетов (nail / kat / tiel / ornith-compact):
./install.sh --preset nail

# Другая папка/subvolume и порт:
./install.sh --models-dir /mnt/nvme/models --port 8090

# Пропустить долгую проверку SHA-256 и ожидание загрузки весов:
./install.sh --skip-sha256 --skip-test
```

---

## 5. Способ Б: пошаговая ручная установка

```bash
# 1. Клонируем репозиторий
git clone https://github.com/fastforsage/restrata.git
cd restrata
chmod +x install.sh manage.sh scripts/*.sh

# 2. Готовим подпапки внутри несжатого subvolume (chattr +C — пока папка пуста!)
chattr +C /home/admin/models
mkdir -p /home/admin/models/.strata/data /home/admin/models/.strata/configs /home/admin/models/.tmp
cp .env.example .env        # в .env.example уже прописаны пути /home/admin/models/*

# 3. Скачиваем Ornith-1.5 APEX-MTP-I-Quality (23.7 ГБ) напрямую в subvolume
./scripts/download-model.sh --preset ornith --dir /home/admin/models

# 4. Запускаем контейнер
docker compose --env-file .env -f docker-compose.run.yml pull
docker compose --env-file .env -f docker-compose.run.yml up -d

# 5. Смотрим прогресс извлечения токенизатора и загрузки весов в VRAM + RAM
docker compose --env-file .env -f docker-compose.run.yml logs -f
```

После запуска сервис доступен на порту `8085`:
- **Web UI (чат)**: `http://<IP_хоста>:8085/` · **Монитор запросов**: `/api-monitor`
- **OpenAI API**: `http://<IP_хоста>:8085/v1` (`/v1/chat/completions`, `/v1/models`)
- **Anthropic API (Claude Code)**: `http://<IP_хоста>:8085` (`/v1/messages`)
- **Healthcheck**: `http://<IP_хоста>:8085/health`

---

## 6. Проверка после установки

```bash
./manage.sh status       # контейнер, /health, VRAM карты, VmLck в RAM, флаги Btrfs
./manage.sh btrfs-check  # +C на папках и каждом .gguf, compression=none, compsize
./manage.sh disk-check   # замер чтения с диска ДО/ПОСЛЕ ответа модели
./manage.sh test         # генерация кода на русском + скорость (ток/с)
```

Ожидаемый результат:
- `./manage.sh status` → `card0: VRAM ~15.2 / 16.00 GiB`, `VmLck: ~10600000 kB` (~10.2 GiB) у процесса `strata-poly`;
- `./manage.sh btrfs-check` → `[OK] ... флаг +C (NODATACOW)` на папке и на всех `.gguf`;
- `./manage.sh disk-check` → `Итог замера диска за время генерации: прочитано 0 КиБ`;
- `./manage.sh test` → **~24–38 ток/с** эффективной скорости на агентских задачах (благодаря MTP).

Контроль на уровне самой Btrfs:
```bash
sudo compsize /home/admin/models
# Type       Perc     Disk Usage   Uncompressed Referenced
# TOTAL      100%     23.7GiB      23.7GiB      23.7GiB     <- только "none", ни одного zstd
```

---

## 7. Подключение кодинг-агентов (Roo Code, Kilo Code, Cline, Claude Code, OpenCode, Aider)

Пусть IP машины с MI50 — `<IP_СЕРВЕРА>` (или `127.0.0.1`), порт — `8085`.

### Системная инструкция для `Ornith-1.5` (добавьте в Custom Instructions / `CLAUDE.md` / `AGENTS.md`)
```text
Общайся и пиши пояснения на русском языке.
В блоке размышлений (<think>) формулируй план предельно сжато (2–4 коротких пункта без повторов) и сразу переходи к вызову инструментов или правке кода.
```

### 7.1. Roo Code / Kilo Code / Cline (расширения VS Code)
- **API Provider**: `OpenAI Compatible`
- **Base URL**: `http://<IP_СЕРВЕРА>:8085/v1`
- **API Key**: `none` *(или значение `STRATA_API_TOKEN` из `.env`, если задавали)*
- **Model ID**: `ornith-1.5-35b-a3b-apex-mtp-i-quality`
- **Context Window**: `131072` · **Temperature**: `0.6`

### 7.2. Claude Code CLI (нативный Anthropic API `/v1/messages`, без прокси)
```bash
export ANTHROPIC_BASE_URL="http://<IP_СЕРВЕРА>:8085"
export ANTHROPIC_API_KEY="restrata-local"
claude
```

### 7.3. OpenCode (`~/.config/opencode/opencode.json`)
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

### 7.4. Aider
```bash
OPENAI_API_BASE="http://<IP_СЕРВЕРА>:8085/v1" \
OPENAI_API_KEY="none" \
aider --model openai/ornith-1.5-35b-a3b-apex-mtp-i-quality --temperature 0.6
```

### 7.5. Агенты и GUI, которые сами живут в Docker-контейнерах (DeepSeek-Harness, Open WebUI и т.п.)

Если клиент-приложение запущено как контейнер на том же хосте, **`127.0.0.1` внутри него указывает на сам этот контейнер** — до restrata он не достучится. Вместо IP подключите контейнер клиента к сети restrata и обращайтесь по имени контейнера:

```yaml
# в compose клиента:
services:
  client:
    networks:
      - restrata_default          # сеть проекта restrata (создаётся его compose)
networks:
  restrata_default:
    external: true
```

```yaml
# настройки провайдера внутри такого клиента:
Base URL: http://restrata:8085/v1     # Docker DNS резолвит имя контейнера
API Key:  <значение STRATA_API_TOKEN из .env restrata>
Model ID: ornith-1.5-35b-a3b-apex-mtp-i-quality
```

Проверка доступности изнутри контейнера клиента:
```bash
docker exec <контейнер_клиента> sh -c 'wget -qO- http://restrata:8085/v1/models 2>/dev/null || curl -s http://restrata:8085/v1/models'
# если wget/curl в контейнере нет (многие node-образы) — используйте встроенный fetch:
docker exec <контейнер_клиента> node -e "fetch('http://restrata:8085/v1/models').then(r=>r.text()).then(t=>console.log(t.slice(0,300))).catch(e=>console.error('ERR:',e.message))"
# ERR getaddrinfo ENOTFOUND -> контейнер не в сети restrata_default: docker network connect restrata_default <контейнер_клиента>
```

Альтернатива без общей сети — обращение к хосту через спец-имя `host.docker.internal`. В compose клиента добавьте:
```yaml
services:
  client:
    extra_hosts:
      - "host.docker.internal:host-gateway"
```
и используйте Base URL `http://host.docker.internal:8085/v1` (порт 8085 должен быть опубликован на хосте — в restrata это уже так).

> ⚠️ Протокол выбирайте **«Chat Completions»** (`/v1/chat/completions`), а не «Responses» (`/v1/responses`) — PolyStrata реализует OpenAI Chat Completions и Anthropic `/v1/messages`, но не OpenAI Responses API.

---

## 8. Переключение на другие модели

```bash
./manage.sh models        # список скачанных .gguf в /home/admin/models + активная модель
./manage.sh switch nail   # Nail-Qwen3.6-35B-A3B-MTP UD-Q4_K_XL (22.9 ГБ, русский 10/10)
./manage.sh switch kat    # KAT-Coder-V2.5-Dev APEX-MTP-I-Balanced (26.2 ГБ, tool-calls 0.28% брака)
./manage.sh switch tiel   # Tiel-Coder-35B-A3B-MTP UD-Q4_K_XL (22.7 ГБ, SWE-bench Live 48%)
./manage.sh switch ornith # обратно на Ornith-1.5 APEX-MTP-I-Quality (23.7 ГБ)
```
Скрипт сам докачает файл при необходимости (снова напрямую в несжатый subvolume), обновит `STRATA_MODEL` в `.env` и пересоздаст контейнер.

---

## 9. Тюнинг производительности gfx906

Ориентиры сообщества (xxDoman/strata-gfx906, тот же апстрим-движок Niko1221/Strata, MI50): decode **54–68 ток/с** на Ornith Q4_K_M и prefill **500–1000 ток/с** при заводском лимите 225 Вт. Наш стенд: decode 58–62 ток/с — **паритет по decode**; отстаёт prefill. Ниже — проверенные переключатели, все уже прописаны в `.env.example` / Compose.

### 9.1. Переключатели движка (переменные окружения)

| Переменная | Эффект | Условия/источник |
|---|---|---|
| `STRATA_HIP_PROMPT_F16=1` | **prefill +11–14%**, первый токен раньше; decode не меняется; чуть меняет округление промпта (KL ~0.005) | В апстриме на gfx906 **не включён по умолчанию** («every other card needs =1»). Качество проверено: KL 0.00549 против 0.00621 у старого пути |
| `STRATA_GFX906_ATTN_QUERY_SWIZZLE=1` | INT8 batched-QSA (prefill/verify/MTP): **компонента +14.6%**, на уровне модели ~+1.2% к prefill | **Выход побайтово идентичен** (24/24 прогонов сравнения) — включать безопасно. Есть только в gfx906-сборке, guard проверяет устройство |
| `STRATA_HIP_VALUE_SPLIT=1` | Разбиение value-редукции на части по 1024 ключа; геометрия **именно Qwen3.6-35B** (D256, GQA 8, ≥12288 ключей) | Дополнительной VRAM не занимает; движок пишет в лог, доступен ли путь |
| `STRATA_GFX906_ATTN_REDUCE12=0` | Экспериментальный reduce-вариант attention | По умолчанию выкл.; включайте только под собственный A/B |
| `STRATA_ENGINE_NICE=0` | Убирает `nice +5` (движок думает, что у вас десктоп на iGPU) | Только на headless-сервере |

Проверить, что переключатели скомпилированы в ваш бинар:
```bash
docker exec restrata bash -c "strings /usr/local/bin/strata-poly | grep -E 'STRATA_GFX906_ATTN|STRATA_HIP_VALUE_SPLIT' | sort -u"
```

### 9.2. Аргументы движка (`STRATA_EXTRA_ARGS`)

- **`--prefill 8192`** — крупный чанк промпта (по умолчанию 4096/2048/1024 в зависимости от свободной VRAM). Меньше запусков ядер → быстрее prefill. Если движок ругнётся на нехватку VRAM под арены — верните `--prefill 4096`.
- **`--spec 4 --spec-min-p 0.5`** — длина MTP-драфта 4 с порогом принятия 0.5 (все производительные конфиги сообщества используют `--spec 3/4`; на агентском коде acceptance 88–95%). При деградации качества ответов верните `--spec 3`.
- **Вторая карта MI50** — добавьте `--pipeline-windows 2 --trim-stage-weights`: следующее окно верификации стартует, пока вторая карта дочитывает текущее. Измерено сообществом: decode **49.2 → 66.9 ток/с (+36%)** на 2× MI50 16 ГБ (медиана 7 прогонов).
- **CPU-потоки**: в логе `NN CPU threads` = физические ядра. Decode «RAM-экспертов» упирается в пропускную способность памяти — включите XMP/DOCP (DDR4-3600 и выше) и не нагружайте CPU фоновыми задачами.

### 9.3. Таблица решений rocBLAS (prefill +10–24%; пока вручную)

FP16-путь промпта может брать решения из таблицы rocBLAS (`STRATA_ROCBLAS_TUNING=<файл>`): в сообществе даёт **+19.7–24.2% prefill** и первый токен на 16–20% раньше, decode без изменений. Нюанс: апстрим-ридер читает таблицы, калиброванные под конкретную архитектуру **и версию rocBLAS**; у нас база `mixa3607/rocm-gfx906:10.1-complete` — чужая таблица (например, от xxDoman под rocBLAS 5.2.0) не загрузится (guard сверяет версию, движок честно напишет в лог, почему нет). Пока оставляем пустым; при желании таблицу можно откалибровать под свою версию rocBLAS (инструменты `terminal/tools/hip/`, smoke-тест `hip_prefill_rocblas_gemm`) и включить переменную.

### 9.4. Huge pages для залоченных экспертов

Движок использует 2 МиБ huge pages под resident-арену, если ядро их зарезервировало (замер апстрима: промпт 651 → 694 ток/с без/с пулом). Зарезервируйте с запасом на ~12 ГиБ экспертной копии:

```bash
echo 'vm.nr_hugepages=6144' | sudo tee /etc/sysctl.d/99-strata.conf   # 6144 x 2 МиБ = 12 ГиБ
sudo sysctl --system    # требуется столько же свободной RAM прямо сейчас
cat /proc/meminfo | grep -E 'HugePages_(Total|Free)'
```
Откат: положите в тот же файл `vm.nr_hugepages=0` и перезагрузитесь. Учтите: эти 12 ГиБ перестают быть доступны обычным приложениям — на хосте с ровно 32 ГиБ сначала проверьте `free -h`.

### 9.5. Лимит питания MI50

Замеры сообщества сделаны при **заводском лимите 225 Вт**. Проверьте свою карту (у вас card1):
```bash
sudo rocm-smi --showpower --showclocks --device 1
# если лимит занижен (например, 150 Вт) поднимите до заводского:
sudo rocm-smi --setpoweroverdrive 225 --device 1     # сбрасывается после ребута
```
Следите за температурой (в `./manage.sh status` она уже показывается); при троттлинге (>90°C) почистите корпус/радиатор.

### 9.6. MTP draft-vocab под код + русский (опционально, decode +2.7–3.1% на коде)

Встроенный сабсет `draft_vocab.bin` собран из английского и кода — отлично подходит агентному кодингу, но русские токены он почти не драфтит (acceptance MTP на русских ответах просядет). Корректность при этом **не страдает никогда** (верификация идёт по полному словарю), меняется только скорость драфта. Если хотите и код и русский — соберите сабсет с кириллицей:

```bash
docker exec restrata ls /workspace/data/draft_vocab.bin        # проверить наличие базы
docker exec restrata /workspace/.venv/bin/python /workspace/terminal/tools/draft_vocab.py \
  --gguf /models/Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf \
  --base /workspace/data/draft_vocab.bin --add cyrillic \
  --out /data/packs/ornith-1.5-35b-a3b-apex-mtp-i-quality/rt/draft_vocab.bin
# затем добавьте в STRATA_EXTRA_ARGS:
#   --mtp-draft-vocab /data/packs/ornith-1.5-35b-a3b-apex-mtp-i-quality/rt/draft_vocab.bin
```

### 9.7. Как мерить результат

Коротких запросов недостаточно — смотрите скорость именно prefill/decode в логе движка (`./manage.sh logs`, строки `answering: ... tok/s`) на **реальном длинном промпте** (2–8К токенов, как у агентов). Первый запрос после старта — прогрев; сравнивайте вторые-третьи, меняя один переключатель за раз.

---

## 10. Обновление системы

```bash
git pull                                  # новые версии скриптов
./manage.sh pull                          # свежий образ fastforsage/restrata-gfx906:latest
./manage.sh restart                       # применить
```
Веса моделей и `expert-profile.txt` при обновлении образа **не трогаются** — они лежат в `/home/admin/models` на хосте.

---

## 11. Решение частых проблем

1. **Нет доступа к Docker (`permission denied`)** — `sudo usermod -aG docker $USER && newgrp docker` или запуск через `sudo`.
2. **Мало свободной ОЗУ на старте (движок падает на `mlock`)** — уменьшите в `.env` `STRATA_CONV_CACHE_MIB=1024` (или `0`), закройте тяжёлые приложения, затем `./manage.sh restart`. Проверка залоченной RAM: `./manage.sh status` → `VmLck`.
3. **`sudo compsize /home/admin/models` показывает `zstd`** (файлы записаны до `chattr +C` или скопированы reflink со сжатого `/home/admin`) — выполните `./manage.sh btrfs-fix` (перепишет файлы через `cp --reflink=never` в новый `+C` inode, оригинал не удаляется до проверки размера).
4. **Раздел смонтирован с `compress-force=zstd`** — помните: `btrfs property set ... compression none` при этом **игнорируется**; спасает только `chattr +C` (скрипты выставляют его автоматически).
5. **Не дефрагментируйте `/home/admin/models`** (`btrfs filesystem defrag -r` **включает** сжатие обратно — режима «без сжатия» у defrag нет).
6. **Медленно качает с Hugging Face / обрывы** — `HF_ENDPOINT=https://hf-mirror.com ./scripts/download-model.sh --preset ornith`; докачка с места обрыва поддерживается (`.gguf.part`), повторный запуск безопасен.
7. **В системе есть встроенное видеоядро AMD (iGPU)** — посмотрите карты (`ls -l /sys/class/drm/card*/device/mem_info_vram_total`), укажите в `.env` индекс MI50 (`HIP_VISIBLE_DEVICES=0` или `1`) и выполните `./manage.sh restart`.
8. **Добавили вторую MI50** — раскомментируйте в `.env` `HIP_VISIBLE_DEVICES=0,1` и `STRATA_GPUS=0,1` (вся модель целиком поместится в 32 ГБ HBM2 двух карт, CPU не участвует), затем `./manage.sh restart`.
9. **Ошибка «недостаточно места» при скачивании** — проверьте `df -h /home/admin/models`; для мелких кастомных GGUF можно ослабить порог: `STRATA_MIN_DISK_GB=3 ./scripts/download-model.sh --repo ORG/REPO --file small.gguf`.
10. **Сервер отвечает, но агенты получают 401** — в `.env` задан `STRATA_API_TOKEN`; укажите его же в настройках агента (или оставьте пустым для доступа без пароля в доверенной сети).
11. **`no VRAM for the expert staging buffer (630 MiB): out of memory` и контейнер циклически перезапускается** — VRAM занята кем-то ещё: остался запущен прежний GPU-сервис (например, старый `gpt-oss`), рабочий стол на iGPU или другой контейнер. Найдите виновника (`rocm-smi` / `docker ps`), остановите его (`docker stop ...`) и уберите из автозапуска (`docker update --restart=no <имя>`), иначе после ребута он снова отнимет VRAM. Если виноват рабочий стол — верните `STRATA_VRAM_RESERVE_MIB=1024` (или уменьшите `STRATA_CONTEXT` до `65536`).
12. **В логах `engine priority: nice +5 (built-in Radeon graphics ...)`** — это не ошибка: движок заметил iGPU и просто вежливо уступил ему приоритет CPU. На сервере без монитора можно отключить: `STRATA_ENGINE_NICE=0` в `.env`.
13. **`disk-check` прочитал сотни МБ при первом запросе** — первый запрос после старта может подчитывать служебные данные (импорты Python, прогрев), поэтому скрипт делает **прогревочный + измеряемый** запросы и меряет только второй. Если и второй замер большой — смотрите вывод строк лога движка (появится ниже итога) и `VmLck` процесса `strata-poly`: при `VmLck < 1 GiB` mlock не сработал из-за нехватки свободной RAM — закройте тяжёлые приложения (`free -h`), при необходимости уменьшите `STRATA_CONV_CACHE_MIB` и сделайте `./manage.sh restart`. Единичные **десятки МиБ** во втором замере — это фоновый шум хоста (рабочий стол, Docker, журналы), а не веса: скрипт печатает разбивку по устройствам, и чтение весов выглядело бы как сотни МиБ–ГиБ за запрос.
14. **В старых версиях `manage.sh` (до коммита с fix) `status` показывал `Name: docker-init, VmLck: 0 kB`** — это был баг поиска PID (`pgrep -f` матчил bootstrap-скрипт PID 1, а не движок). Обновитесь: `git pull && ./manage.sh restart` не требуется, достаточно обновить скрипт.
15. **GUI-клиент в другом Docker-контейнере пишет `could not reach http://127.0.0.1:8085/v1/models`** — `127.0.0.1` внутри контейнера клиента указывает на сам клиент. Подключите его контейнер к сети `restrata_default` и используйте `http://restrata:8085/v1` (см. §7.5). Также проверьте, что протокол — **Chat Completions**, а не «OpenAI Responses» (`/v1/responses` restrata не реализует).
