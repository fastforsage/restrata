# Подробная инструкция по установке и настройке `restrata-gfx906`

Примеры и исторические замеры ниже относятся к стенду **16 ГБ VRAM + 32 ГБ системной RAM** с моделью **`Ornith-1.5-35B-A3B-APEX-MTP-I-Quality` (23.7 ГБ, все 256 экспертов + встроенный MTP)** и хранением весов в отдельном **Btrfs subvolume `/home/admin/models`** — без влияния сжатия и CoW на CPU и скорость.

**Перед установкой.** Возможности, память и скорость зависят от GPU, модели, файла и версии образа. Исторические цифры Ornith ниже не относятся к Nemotron. Экспериментальные адаптеры не прошли полную приёмку; текущий статус — в [README](README.md#состояние-моделей-и-диагностики) и [плане Nemotron](docs/NEMOTRON-PLAN.md). `latest` и изолированный `webdiag-<sha>` — разные образы; успешная сборка не доказывает выполнение на GPU.

**Сеть и безопасность.** По умолчанию `.env.example` слушает `0.0.0.0:8085` с ключом `1234`. Перед доступом по сети задайте свой непустой `STRATA_API_TOKEN`, ограничьте `STRATA_BIND_HOST` и доступ межсетевым экраном/защищённым прокси. В стандартном Compose пустое значение подставляет `1234` из-за `${STRATA_API_TOKEN:-1234}`; не рассчитывайте им отключить авторизацию. При прямом запуске компонентов пустой токен может отключить проверку. Не публикуйте API и отчёты, содержащие приватные данные, в открытом доступе. Прочитайте команды, меняющие Btrfs, huge pages, вентиляторы и питание GPU; они требуют соответствующих прав и могут влиять на систему.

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
10. [A/B-тест: основной движок Strata (образ xxdoman/strata-mi50)](#10-ab-тест-основной-движок-strata-образ-xxdomanstrata-mi50)
11. [Обновление системы](#11-обновление-системы)
12. [Решение частых проблем](#12-решение-частых-проблем)
13. [Вентиляторы](#13-вентиляторы-турбина-gpu-и-вентиляторы-материнской-платы)
14. [Панель «Система»](#14-панель-система-внутри-родного-веба-8085)
15. [Веб-диагностика и экспериментальная Nemotron](#15-веб-диагностика-и-экспериментальная-nemotron)

---

## 1. Как распределится память и почему важен `chattr +C` на Btrfs

### Исторический пример размещения Ornith (не универсальная гарантия)
- **В 16 ГБ HBM2 на MI50**: ~4.4 ГБ dense-слоёв и KV-кэша (**128K токенов, `q8_0`**) + **~11.4 ГБ** самых частых экспертов (53% модели).
- **В 32 ГБ системной RAM**: **~10.2 ГБ** оставшихся экспертов, запертых через `mlock()` (`STRATA_EXTRA_ARGS=--lock-experts`), + до 4 ГБ кэша диалогов/субагентов (`STRATA_CONV_CACHE_MIB=4096`).
- В этой исторической конфигурации сообщалось отсутствие чтений весов с SSD во время ответа. `mlock` защищает только успешно залоченные страницы; проверьте `VmLck`, ошибки, swap и реальные чтения. Другие адаптеры, включая Nemotron, могут использовать mmap и синхронно переносить веса в GPU.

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
5. Один из поддерживаемых `.gguf` (скачается автоматически): пресеты `ornith` (23.7 ГБ, по умолчанию), `nail` (22.9 ГБ), `kat` (26.2 ГБ), `tiel` (22.7 ГБ), `ornith-compact` (17.4 ГБ) — все с 256/256 экспертами и MTP; `qwopus` (~26 ГБ, Qwopus3.6-35B APEX-MTP), `inkling` (17.6 ГБ, Inkling 2 Mini — looped-MoE, без MTP) и `pplx` (16 ГБ, Perplexity PPLX 27B — качается для проверки, движок arch qwen35 ещё не запускает). Экспериментальные `qwen35` (22.3 ГБ) и `qwen4` (37.3 ГБ) тоже доступны через `--preset`.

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

# Другая модель из пресетов (nail / kat / tiel / ornith-compact / qwopus / qwen35 / qwen4 / inkling / pplx):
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
- **Web UI (чат)**: `http://<IP_хоста>:8085/` — вкладки: «Монитор» (системная панель), «Запросы»
  (встроенный API-монитор), «Модели», «Замеры» (benchmark: короткий прогон как `./manage.sh test`
  и длинный decode на 1500 токенов; история и кнопка «Копировать результат»), «Настройки»,
  «О программе»
- **API-ключ по умолчанию**: `1234` (Bearer; задайте уникальное значение `STRATA_API_TOKEN` в `.env`; пустое значение в стандартном Compose возвращает `1234`). Панели и клиентам укажите выбранный ключ,
  либо свой ключ, если меняли.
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
- **API Key**: `1234` *(дефолт `STRATA_API_TOKEN`; своё значение из `.env`, если меняли)*
- **Model ID**: `ornith-1.5-35b-a3b-apex-mtp-i-quality`
- **Context Window**: `131072` · **Temperature**: `0.6`

### 7.2. Claude Code CLI (нативный Anthropic API `/v1/messages`, без прокси)
```bash
export ANTHROPIC_BASE_URL="http://<IP_СЕРВЕРА>:8085"
export ANTHROPIC_API_KEY="<STRATA_API_TOKEN>"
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
        "apiKey": "<STRATA_API_TOKEN>"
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
OPENAI_API_KEY="<STRATA_API_TOKEN>" \
aider --model openai/ornith-1.5-35b-a3b-apex-mtp-i-quality --temperature 0.6
```

### 7.5. Агенты и GUI, которые сами живут в Docker-контейнерах (DeepSeek-Harness, Open WebUI и т.п.)

Если клиент-приложение запущено как контейнер на том же хосте, **`127.0.0.1` внутри него указывает на сам этот контейнер** — до restrata он не достучится. Вместо IP подключите контейнер клиента к docker-сети `llm-net` (дефолтная сеть restrata, переопределяется `STRATA_NETWORK` в `.env`) и обращайтесь по имени контейнера:

```yaml
# в compose клиента:
services:
  client:
    networks:
      - llm-net                   # дефолтная сеть restrata (создаётся её compose)
networks:
  llm-net:
    external: true
```

```yaml
# настройки провайдера внутри такого клиента:
Base URL: http://restrata:8085/v1     # Docker DNS резолвит имя контейнера
API Key:  1234                          # дефолт STRATA_API_TOKEN (своё — если меняли в .env)
Model ID: ornith-1.5-35b-a3b-apex-mtp-i-quality
```

Проверка доступности изнутри контейнера клиента:
```bash
docker exec <контейнер_клиента> sh -c 'wget -qO- http://restrata:8085/v1/models 2>/dev/null || curl -s http://restrata:8085/v1/models'
# если wget/curl в контейнере нет (многие node-образы) — используйте встроенный fetch:
docker exec <контейнер_клиента> node -e "fetch('http://restrata:8085/v1/models').then(r=>r.text()).then(t=>console.log(t.slice(0,300))).catch(e=>console.error('ERR:',e.message))"
# ERR getaddrinfo ENOTFOUND -> контейнер не в сети llm-net: docker network connect llm-net <контейнер_клиента>
```

Альтернатива без общей сети — обращение к хосту через спец-имя `host.docker.internal`. В compose клиента добавьте:
```yaml
services:
  client:
    extra_hosts:
      - "host.docker.internal:host-gateway"
```
и используйте Base URL `http://host.docker.internal:8085/v1` (порт 8085 должен быть опубликован на хосте — в restrata это уже так).

> ⚠️ Для примера выбирайте **«Chat Completions»** (`/v1/chat/completions`). Поддержка других протоколов и возможностей зависит от версии PolyStrata и клиента; не предполагайте совместимость каждого сценария без проверки.

---

## 8. Переключение на другие модели

```bash
./manage.sh models        # список скачанных .gguf в /home/admin/models + активная модель
./manage.sh switch nail   # Nail-Qwen3.6-35B-A3B-MTP UD-Q4_K_XL (22.9 ГБ; качество русского проверяйте самостоятельно)
./manage.sh switch kat    # KAT-Coder-V2.5-Dev APEX-MTP-I-Balanced (26.2 ГБ)
./manage.sh switch tiel   # Tiel-Coder-35B-A3B-MTP UD-Q4_K_XL (22.7 ГБ)
./manage.sh switch ornith # обратно на Ornith-1.5 APEX-MTP-I-Quality (23.7 ГБ)
```
Скрипт сам докачает файл при необходимости (снова напрямую в несжатый subvolume), обновит `STRATA_MODEL` в `.env` и пересоздаст контейнер.

---

## 9. Тюнинг производительности gfx906

Ориентир — собственные замеры `strata-poly` на стенде MI50 16 ГБ: decode 58–62 ток/с на Ornith (см. README). Эффект настроек ниже проверяйте A/B-замерами на том же оборудовании и с одинаковым окружением. Настройки основного движка, не действующие в `strata-poly`, перечислены в §9.5.

### 9.1. Что реально действует в `strata-poly`

| Переключатель | По умолчанию | Что делает |
|---|---|---|
| `STRATA_HIP_VALUE_SPLIT=1` | off | Разбиение value-редукции на части по 1024 ключа. Срабатывает **только на геометрии Qwen3.6-35B**: dim 256, 16 голов / 2 KV-головы (группа 8), полные attention-слои без sliding window, ≥ 12288 ключей в кэше. Выход побайтово идентичен обычному пути. **Уже включён в нашем Compose** |
| `STRATA_HIP_SPLIT_ATTEND=1` | off | Flash-decoding всей attention по q8_0-кэшу: ключи/значения читаются по одному разу на все токены запуска. Условия: ≥ 4096 ключей, головы 256 значений группами по 8, q8_0 KV. Для длинных агентских промптов; включайте под свой A/B |
| `STRATA_HIP_PREFILL_FP32=2` | off | Собственные prefill-GEMM-ядра (`hip_prefill_gemm.cuh`) читают q8-кэш как есть — без FP32-копии ключей и workspace под продукты. `=1` — те же продукты на FP32-входах (нужен workspace). **Кандидат A/B**; в Compose прокидывается |
| `STRATA_POLY_STREAM_STAGE=1` | off | Streaming CPU stores при staging экспертов RAM→VRAM — копии перекрываются с расчётом. Движок пишет в лог `streaming CPU stores for expert staging` либо `unsupported CPU build; stock copies`. **Кандидат A/B**; в Compose прокидывается |
| `STRATA_POLY_PROMPT_BLAS=1` | off | Все продукты промпта через BLAS вместо собственных MMQ-тайлов карты. На gfx906 чистый A/B (MFMA против dp4a) — может дать и плюс, и минус. **Кандидат A/B**; в Compose прокидывается |
| `STRATA_ROUTE_TAIL_SKIP=7` (= `--tail-skip 7`) | off | CPU-эксперт, которого каждый токен вызова ставит в хвост (7-й или ниже), не считается вовсе: **decode +~2%** на одной MI50 (в layer-split эффект ~0%). Немного меняет ответы — включайте осознанно |
| `STRATA_ENGINE_NICE=0` | auto | Убирает `nice +5` (движок уступает CPU, если видит десктопный iGPU). На headless-сервере — выключить. **Уже включён** |
| `--prompt-batch N` | 1024 | Токенов промпта в одном `eval()`. Скретч ≈ **1.4 МиБ VRAM на токен**: 1024 → ~1.4 ГиБ, 4096 (максимум) → ~5.7 ГиБ. На заполненной карте (наш случай) больший батч вытеснит экспертов из VRAM в RAM и замедлит decode — **оставьте 1024** |
| `--threads N` | ядра CPU | Потоки под CPU-экспертов и prefill; по умолчанию = физическим ядрам (`NN CPU threads` в логе) |
| `vm.nr_hugepages=6144` | — | Huge pages 2 МиБ под залоченную арену экспертов. См. §9.4 |
| Лимит питания 225 Вт | — | Проверьте текущий лимит: `sudo rocm-smi --showpower --device 1`; поднять: `sudo rocm-smi --setpoweroverdrive 225 --device 1` (сброс после ребута) |

Спекулятивный MTP-драфт у `strata-poly` включён **всегда** (`Options::draft = true`, `window = 0` = модельная глубина) — отдельными флагами его не регулируют, и это нормально.

### 9.2. Проверка буферов и голов (наш стенд: Ornith-1.5-35B-A3B)

Все числа ниже — из кода движка и вашего живого лога:

| Что | Значение | Как проверить |
|---|---|---|
| Головы attention | **16 Q / 2 KV, dim 256** (группа 8) | строка лога `q8_0 KV cache: 544 bytes a row` = 2 KV-головы × 256 × q8_0 (8 блоков × 34 Б = 272 Б на голову). Ровно эта геометрия нужна `VALUE_SPLIT`/`SPLIT_ATTEND` — они совместимы |
| Полные attention-слои | 10 из 40 (остальные — GDN linear) | GDN-состояние окна — **62 МиБ** на снапшот (у Qwen3.6) |
| Скретч промпта | ~1.4 МиБ × `--prompt-batch` (по умолчанию 1024 ≈ 1.4 ГиБ) | движок сам отдаёт под него VRAM, временно урезая кэш экспертов (в логе: `the expert cache 6203 -> 5926 -> ... for the VRAM free now`) |
| Staging-буфер экспертов | **630 МиБ** (варианты narrow/wide/full под VMM) | строка `no VRAM for the expert staging buffer (630 MiB)` появляется только когда VRAM занята кем-то ещё (см. troubleshooting №11) |
| Эксперты | 10 496 всего: 5452 в VRAM + 5044 залочены в RAM | строки `N of 10496 routed experts in VRAM` и `M GiB of experts outside VRAM locked in RAM`; `VmLck ~10.6 ГБ`, `VmSwap: 0` |
| Командные списки | у poly НЕТ `--prefill/--spec/--spec-min-p` | неизвестный аргумент → `strata-poly: unknown option ...`, код выхода 2. Не копируйте флаги из документации основного движка! |

Проверить, что переключатели скомпилированы в ваш бинар:
```bash
docker exec restrata bash -c "strings /usr/local/bin/strata-poly | grep -E 'STRATA_HIP_VALUE_SPLIT|STRATA_HIP_SPLIT_ATTEND|STRATA_ROUTE_TAIL_SKIP' | sort -u"
```

### 9.3. `./manage.sh perf-check` — сводка тюнинга одной командой

Печатает из лога движка: загрузку, раскладку экспертов, staging-буфер, значения переключателей (как их видит движок), GDN/MMA-статус, скорость последних запросов и попадания эксперт-кэша. Методика A/B: меняйте **один** переключатель, шлите один и тот же длинный промпт (2–8К токенов), сравнивайте строки `answering: ... tok/s` и `done: ... (NN tok/s)` **второго и третьего** запроса (первый — прогрев).

Автопрогон: **`./ab-prefill.sh`** — применяет варианты по очереди (baseline, `SPLIT_ATTEND=1`, `PREFILL_FP32=2`, `STREAM_STAGE=1`, `PROMPT_BLAS=1`), после каждого делает `./manage.sh restart`, шлёт уникальные промпты ~4K токенов (прогрев + 3 замера, `-t`/`-n` — размер и число) и собирает строки движка `strata serve: prompt N tokens = R reused + K read in X ms (Y tok/s)` из `/data/strata.log` — Y и есть скорость префила, R должен быть 0. `.env` возвращается в исходное состояние, результат — таблица в stdout и файл `ab-prefill-results-<время>.txt` (**его скидывайте**). Фильтр вариантов: `--only baseline,split_attend`; прогон без перезапусков: `--dry`.

### 9.4. Huge pages для залоченных экспертов

**Сначала остановите контейнер**: ядро выделяет пул из свободной памяти в момент записи, а работающий
движок держит ~10.6 ГБ mlock — без остановки `sysctl` молча выделит несколько страниц (проверено:
при живом движке `HugePages_Total: 7` вместо 6144, замер идёт без huge pages и выигрыша нет).

Основной путь — скрипт (сам делает stop → drop_caches → compact → sysctl → контроль
`Total=6144` → start → ждёт health → проверяет, что движок пул занял):

```bash
./setup-hugepages.sh                          # 6144 × 2 МиБ = 12 ГиБ; --help: --pages/--no-start/--force
```

Та же последовательность вручную (если нужно разобрать сбой по шагам):

```bash
./manage.sh stop                              # mlock отдан — иначе пул не выделится
sync && sudo sh -c 'echo 3 > /proc/sys/vm/drop_caches'   # кэш модели (~24 ГБ) — главный вор пула:
                                               # без этого ядро выделяет лишь часть (проверено03.12:
                                               # Total=869 при одном только stop)
sudo sh -c 'echo 1 > /proc/sys/vm/compact_memory'        # mlock фрагментировал память — нужен compaction
sudo sysctl vm.nr_hugepages=6144              # 6144 × 2 МиБ = 12 ГиБ (файл 99-strata.conf уже на месте)
grep HugePages_ /proc/meminfo                 # КОНТРОЛЬ: Total=6144; меньше — вставьте free -h и повторите
./manage.sh start                             # (health сразу после старта может не ответить — движок
                                               # грузит модель ~7 с, это нормально)
grep -E 'HugePages_(Total|Free)' /proc/meminfo   # после старта: Free < Total — пул занят;
                                               # Free = Total — пул пустует → откат (см. ниже)
./hugepages-diag.sh                            # полный вердикт одним скриптом: ждать/откатить
./ab-prefill.sh --only baseline -t5000        # замер до/после
```
Пул huge pages — это и есть арена экспертов (арена мапится `MAP_HUGETLB` из пула, а не сверх него),
поэтому 12 ГиБ не удваиваются с mlock. **`strata-poly` этот путь не задействует**: `MAP_HUGETLB`
живёт в `pinned.cu` и вызывается только из арены движка `strata` (expert_source), а `restrata`
собирает `strata-poly` без него. Поэтому после старта смотрите на дельту `HugePages_Free`:
не упал — пул для restrata пустой резерв 12 ГиБ (и make_room при этом дропает кэш каждый старт,
отсюда долгие холодные старты) → откатывайте; вердикт одним скриптом — `./hugepages-diag.sh`.
**Замер стенда (07.12):** до отката baseline **307.7** ток/с префила (decode 70.8), после отката
**344.2** (decode 75.0) — **+11.9% / +5.9%**. Механизм ровно этот: полезных страниц poly не
потребовалось, зато 12 ГиБ отобраны у кэша (make_room дропал его на каждом старте), а ~4 ГиБ
страниц процесса уезжали в своп (VmSwap ≈ 4107 МиБ). На P4b пул без новой проверки не
включать — подсказка в `ab-prefill.sh` при `HugePages_Total=0` уже ссылается на этот замер.
Откат: `vm.nr_hugepages=0` в том же файле + перезапуск:
`echo vm.nr_hugepages=0 | sudo tee /etc/sysctl.d/99-strata.conf && sudo sysctl --system`.
На хосте ровно с 32 ГиБ сначала проверьте `free -h` — зарезервированные страницы недоступны
обычным приложениям.

### 9.5. Что НЕ действует на `strata-poly` (не ищите)

Эти твики относятся к основному движку `strata` (его собирает xxDoman/strata-mi50 и другие упаковки), а `restrata` собирает агентный `strata-poly` со своей attention/GEMM-веткой:

- `STRATA_HIP_PROMPT_F16` (FP16 prompt-GEMM) — в poly путь промпта другой (MMQ + собственные ядра);
- таблицы решений rocBLAS основного движка (`tune_rocblas`, строки `f16o`) — poly их не читает: свой формат `STRATA_POLY_ROCBLAS_TUNING_V1` и своя калибровка, см. §9.7;
- `STRATA_GFX906_ATTN_QUERY_SWIZZLE` / `STRATA_GFX906_ATTN_REDUCE12` — это QSA-внимание основного движка; у poly своё (`STRATA_HIP_SPLIT_ATTEND` — его аналог);
- `--pipeline-windows 2` — флаг основного движка; в poly многослойный сплит делается `--layer-split`.

Установка переменных из этого списка безвредна (poly их просто не читает), но и эффекта не даст.

### 9.6. Prefill на 16 ГБ: как он устроен и что крутить (важно понять)

У `strata-poly` prefill длинного промпта — конвейер из трёх стадий, и на карте с 16 ГБ узкое место почти всегда **не GEMM**:

1. **Роутинг и staging**: для каждого слоя объединение (~top-10 на токен × 1024 токена) экспертов, которых нет в VRAM-кэше, копируется из залоченной RAM через **staging-буфер 630 МиБ**. Это уже объём полного слоя — больше не сделать: движок ограничивает буфер одним слоем (`stage_bytes_ = min(запрошено, эксперты_слоя)`), поэтому `--stage-mib 2048` не изменит ничего.
2. **Вычисление staged-экспертов на GPU** пакетами MMQ (dp4a-ядра gfx906). Запуски упаковываются в тайлы по ширине самого большого staged-эксперта: медианный staged-эксперт ~15 строк, поэтому 64-колоночный тайл без настройки заполнен лишь на ~43%. **`STRATA_POLY_STAGED_TILES=8,16,32`** (уже включён в нашем Compose) разбивает staged-экспертов на размерные классы запусков и убирает этот простой.
3. **Attention**: batched QK/AV идут через cuBLAS→rocBLAS (`F16 in → F32 out`), плотные проекции — `cublasSgemm`. Ядро выбирает rocBLAS; таблицу решений подключает §9.7 (включается переменной `STRATA_ROCBLAS_TUNING`).

Decode на 16 ГБ тоже объясняется устройством poly: это **CPU+GPU гибрид**. Эксперты вне VRAM не читаются в GPU, а считаются **на CPU** (`--lock-experts` держит их в mlock-RAM, `NN CPU threads` в логе). Токены, чьи эксперты попали в VRAM-кэш (95%), дают ваши пики 68.6 ток/с; токены с CPU-веткой — просадку среднего до 35–42.

Что крутить decode: `--expert-swaps 16` в `STRATA_EXTRA_ARGS` (параллельная подкачка экспертов в кэш во время генерации), `--threads` = физические ядра, XMP/DOCP в BIOS (CPU-ветка упирается в пропускную способность RAM), второй MI50 через `--layer-split` (убирает CPU-ветку полностью).

### 9.7. rocBLAS-решения для poly: сделано и как включить

Идея «взять таблицы xxDoman и вшить в restrata» в лоб **не работает**: их таблицы (`gfx906-rocblas-5.2.0...`) калиброваны под основной движок `strata` и его FP16→FP16 GEMM-путь (`f16o`-строки), а в poly этого пути нет. Поэтому poly калибруется **своим тюнером**, и цепочка уже собрана:

1. **Тюнер** `tune_rocblas_poly` (лежит в образе; хост-скрипт `./poly-tune.sh`) — перебирает решения `rocblas_gemm_ex_get_solutions` на фактических f32-формах poly (`Sgemm` плотных проекций и indexer), пишет таблицу с порогом `--min-gain 1.05`. **Гейт на вашем MI50 пройден**: `device_arch=gfx906 rocblas_version=5.7.0.39d8d60365d shapes=21 min_gain=1.050` — 9 форм получили решение (лучший выигрыш 4.87× на форме 128×256×2560), 12 остались `default`. Таблица: `./rocblas-poly-tuning.txt` на хосте (в контейнере — `/data/rocblas-poly-tuning.txt`).
2. **Патч** `poly-rocblas-gemm.patch` (третий в Dockerfile): обёртки `rocblas_tuning::poly_sgemm` / `poly_sgemm_strided_batched` на семи f32-сайтах `kernels.cu` (плотные проекции, indexer, batched-проекции и batched-внимание) зовут `rocblas_gemm_ex` / `rocblas_gemm_strided_batched_ex` с solution из таблицы. Читается переменная `STRATA_ROCBLAS_TUNING` в формате `STRATA_POLY_ROCBLAS_TUNING_V1` с guard по архитектуре и версии rocBLAS — чужая таблица (включая таблицы основного движка) отвергается. Нет строки, `default` или решение отказалось — оригинальный вызов побайтово; решение, отвергнутое rocBLAS трижды, сбрасывается для этой формы.
3. **Включение**:

```bash
echo 'STRATA_ROCBLAS_TUNING=/data/rocblas-poly-tuning.txt' >> .env
./manage.sh restart
```

В логе первая строка `strata-poly: rocBLAS tuning: 21 rows (9 with a solution) ...` подтверждает, что таблица применена. Строка **ленивая** — печатается на первом f32-GEMM через обёртку, поэтому проверяется **одним запросом сразу после restart, до A/B**. **Грести нужно файл лога движка, а не `docker logs`**: stderr движка сервер пишет в `/data/strata.log` (`server.py: stderr=self.log`), в `docker logs restrata` его нет — grep по `docker logs` всегда пуст и ничего не доказывает:

```bash
docker exec restrata grep -a rocBLAS /data/strata.log | tail -40
# или готовая диагностика всей цепочки (образ → env → таблица → бинарник → лог):
./diag-rocblas.sh
```

Пусто при заданном env — значит, обёртки на этом запросе не вызывались (см. «Если дельта нулевая» ниже). Повторный grep после `ab-prefill.sh` бесполезен: скрипт в конце делает `restore_env` + `restart`, контейнер пересоздаётся и лог замера уничтожается.

`STRATA_ROCBLAS_VERBOSE=1` (пробрасывается compose'ом) добавляет лог каждого решения, **каждой запрошенной формы без решения** — `strata-poly: rocBLAS tuning: no solution for TN m=6144 n=256 k=2560 (table row absent)` (причины: `absent` / `is default` / `was dropped` / `did not prepare`), одна строка на форму, — и итоговый счётчик `tuned=... fallbacks=... misses=...` при остановке. Список фактических форм и есть вход для повторного тюнинга `./poly-tune.sh --case T,N,M,N,K ...`.

Ожидаемый эффект **не гарантирован** и проверяется измерением на нашем стенде: у poly f32-продукты и набор ядер отличаются от основного движка. Замер: `./ab-prefill.sh --only baseline -t5000` против baseline 344.2 (§9.1).

**Если дельта нулевая** — по порядку: (1) `docker exec restrata grep -a rocBLAS /data/strata.log` после одиночного запроса (или `./diag-rocblas.sh`): строки нет → обёртки не вызываются, смотрите, какие из семи сайтов вообще активны на этой модели/конфигурации (`dsa_attend`/`idx_score_batch` — только GLM5-next; kv-ветка :5208/:5217 — только при `STRATA_HIP_PREFILL_FP32≥1`; :3561/:3565 — только F32/BF16-веса при префилле `n≥32`, причём :3561 — при `groups==1 && n_out>256`, :3565 — при `groups>1` (на квантованных моделях все линии идут в mmq/mmvq — эти два сайта и так мертвы, `./diag-rocblas.sh` п.8 показывает типы тензоров); (2) строка есть → `STRATA_ROCBLAS_VERBOSE=1` + один запрос → список `no solution for ...` → перетюнинг сетки `--case` по реальным формам; (3) `misses=0` и решения применяются, а выигрыша нет → решений мало или их доля в prefill мала — честный вывод фиксируется здесь.

**Альтернатива пересборке уже сегодня**: держать оба контейнера (§10) и промпт-тяжёлые задачи (первичное чтение больших файлов агентом) гнать через A/B-движок на порту 8086 — его prefill-стек с таблицами уже собран и измерен.

### 9.8. Экосистема mixa3607: разгон HBM2, лимитов и дешёвая пересборка с `max-ilp`

Форк/экосистема [mixa3607/ML-gfx906](https://github.com/mixa3607/ML-gfx906) (мы строимся на их ROCm 10.1) — ещё три реальных рычага, без единой строки патчей в движке:

**1) Разгон HBM2-контроллера (`amdmemtweak`) — главный бесплатный резерв decode.**
Официальные примеры профилей в репо: сток `Uclk=1000 МГц, ref=3900`, memory-OC профиль — **`Uclk=1180 МГц`, rcdrd 16→13, rc 45→44, rp 16→15, rfc 340, rfcpb 100, ref 4500**. У вас 95% чтений экспертов идёт из HBM2 (эксперт-кэш) + KV + attention — всё это memory-bound, ускорение памяти бьёт прямо в ток/с. Эффект разгона необходимо проверить собственным A/B-замером.

```bash
# ставим пакеты из APT-репо gfx906 (Ubuntu 24.04):
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://s3.arkprojects.space/apt-gfx906/ubuntu/gpg -o /etc/apt/keyrings/apt-gfx906.asc
sudo chmod a+r /etc/apt/keyrings/apt-gfx906.asc
echo "Types: deb
URIs: https://s3.arkprojects.space/apt-gfx906/ubuntu
Suites: $(. /etc/os-release && echo $VERSION_CODENAME)
Components: main
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/apt-gfx906.asc" | sudo tee /etc/apt/sources.list.d/gfx906.sources
sudo apt-get update && sudo apt-get install -y amd-memory-tweak amd-tuning rocm-bandwidth-test

# смотрим сток и применяем OC-профиль mixa (VBIOS 113-D1631700-111):
amdmemtweak --current
sudo amdmemtweak --rcdrd 13 --rc 44 --rp 15 --rfcpb 100 --rfc 340 --ref 4500
# замер полосы до/после: rocm-bandwidth-test   (нестабильность = чёрные экраны/артефакты, откат ребутом)
```
Тайминги и Uclk живут до перезагрузки — для постоянного применения есть `amd-tuning` (YAML-профили UPP+таймингов, примеры в `/usr/share/amd-tuning/examples/`).

**2) Лимит питания и частоты (UPP через `amd-tuning`).**
Сток MI50 = **225 Вт, SCLK до 1725 МГц** (в сток-профиле mixa: `SmallPowerLimit1/2=225, BoostPowerLimit=225, FreqTableGfx/8=1725, TdcLimitGfx=330`). Проверьте, что ваша карта (часто майнинговая, с урезанным VBIOS) не зажата на 150–180 Вт и 1400 МГц: `sudo rocm-smi --showpower --showclocks` **под нагрузкой** (стартуйте замер и смотрите второй консолью). Если зажата — `sudo rocm-smi --setpoweroverdrive 225 --device 1` или профиль `amd-tuning`. Prefill (GEMM-bound) реагирует на это почти линейно.

**3) Пересборка restrata с `max-ilp` — дешёвый вариант «варианта 4».**
Официальная сборка Strata у mixa добавляет LLVM-флаг планировщика: `STRATA_CMAKE_HIP_FLAGS="-mllvm -amdgpu-sched-strategy=max-ilp"`. GCN5 (Vega 20) исполняет скалярные и векторные инструкции в разных очередях — планировщик с максимальным ILP лучше заполняет обе очереди в dp4a/MMQ-ядрах poly. Я добавил этот флаг в `Dockerfile` restrata: следующий образ CI (`fastforsage/restrata-gfx906`) будет собран с ним; сравните prefill/decode старого и нового образа на том же тесте. Это был «шаг 1» вместо дорогого rocBLAS-плана §9.7 (позже сделанного): ноль риска по точности — только порядок планирования инструкций, не FP.

**4) Третьи точки A/B (если хочется выжать всё):**
- **llama.cpp-gfx906** от mixa (образы `llama.cpp-gfx906:<ver>-rocm-10.1`, есть `-mxxm` вариант) — llama.cpp умеет `--n-gpu-layers` + вынос MoE на CPU (`--cpu-moe`); на 16 ГБ + 32 ГБ RAM может дать другой профиль decode. Тот же Ornith GGUF, `llama-bench` для чистых цифр.
- **vega20-metrics-exporter** (Prometheus) — следить за clock/power/throttle под нагрузкой во время A/B, чтобы числа были честные.

Чего **не** делать: Hy4-Flash (mixa собирает его для gfx906) — это другое семейство (Qwen3.8-Flash-Next), к нашему qwen35moe отношения не имеет.

---

## 10. A/B-тест: основной движок Strata (образ xxdoman/strata-mi50)

`restrata` собирает **агентный** движок `strata-poly` апстрима Niko1221/Strata. У того же апстрима есть **основной** движок `strata` — именно его (с набором патчей gfx906: FP16 prompt-путь, rocBLAS-таблицы, восстановленный qwen35moe) публикует готовым образом [`xxdoman/strata-mi50`](https://hub.docker.com/r/xxdoman/strata-mi50). У него свой prefill-стек; его производительность на нашем стенде нужно измерить. Запустить его рядом и сравнить на вашей карте можно без пересборки:

```bash
./manage.sh stop                                                       # освободить VRAM (движки делят одну карту!)
docker compose --env-file .env -f docker-compose.ab-xxdoman.yml up -d
# 1) открыть http://<IP>:8091 — web-конфигуратор;
# 2) в разделе Models выбрать готовый .gguf из /models (Ornith-...-I-Quality.gguf уже лежит там);
# 3) Save and load — визард соберёт pack/токенизатор/MTP-драфт в /data (один раз, ~5-10 мин);
# 4) бенчмарк: тот же самый длинный промпт, что у restrata, 2-3 прогона (первый — прогрев):
#    curl http://127.0.0.1:8086/v1/chat/completions ...  (как ./manage.sh test, но порт 8086)
docker compose --env-file .env -f docker-compose.ab-xxdoman.yml down
./manage.sh start                                                      # вернуть restrata
```

Порты A/B-движка намеренно сдвинуты: API — **8086**, конфигуратор — **8091** (чтобы не конфликтовать с restrata). Свои pack/драфты он пишет в `.strata-xxdoman/{data,configs}` внутри папки моделей — данные `strata-poly` не трогает.

### Как читать результат сравнения

- **Смотрите не только среднее, но и разбивку**: в замерах нашего стенда decode достигал пика 68.6 ток/с, а среднее (41.8) проседало на **длинных** генерациях. Учитывайте попадания в эксперт-кэш и работу CPU.
- **Одинаковые условия**: сравнивайте движки на нашей MI50 16 ГБ, с одной моделью, контекстом и параметрами. Учитывайте размещение экспертов в VRAM и RAM.
- **Не предполагайте выигрыш заранее**: влияние FP16 prompt-пути, rocBLAS-таблиц и int8 KV определяйте только собственными A/B-замерами.
- Если A/B на ваших промптах покажет ощутимый выигрыш — можно вести ежедневную работу на A/B-контейнере (у него те же OpenAI `/v1/chat/completions` и Anthropic `/v1/messages`), оставив restrata для агентных задач с `--lock-experts`/эксперт-профилем poly.

### 10.1. Отличия A/B-движка в повседневной эксплуатации

- Настройка модели — через web-конфигуратор (`:8091`), а не через `.env`; API-ключ по умолчанию не установлен — держите порт за NAT/файрволом;
- `expert-profile` у основного движка свой (`expert-profile.bin`), накопленный poly-профиль не переносится — несколько десятков задач на прогрев;
- незнакомые переменные окружения он игнорирует: `STRATA_HIP_VALUE_SPLIT` / `STRATA_HIP_SPLIT_ATTEND` / `STRATA_ROUTE_TAIL_SKIP` — механизмы poly, для основного движка их эффект не заявлен.

---

## 11. Обновление системы

```bash
git pull                                  # новые версии скриптов
./manage.sh pull                          # свежий образ fastforsage/restrata-gfx906:latest
./manage.sh restart                       # применить
```
Веса моделей и `expert-profile.txt` при обновлении образа **не трогаются** — они лежат в `/home/admin/models` на хосте.

---

## 12. Решение частых проблем

1. **Нет доступа к Docker (`permission denied`)** — `sudo usermod -aG docker $USER && newgrp docker` или запуск через `sudo`.
2. **Мало свободной ОЗУ на старте (движок падает на `mlock`)** — уменьшите в `.env` `STRATA_CONV_CACHE_MIB=1024` (или `0`), закройте тяжёлые приложения, затем `./manage.sh restart`. Проверка залоченной RAM: `./manage.sh status` → `VmLck`.
3. **`sudo compsize /home/admin/models` показывает `zstd`** (файлы записаны до `chattr +C` или скопированы reflink со сжатого `/home/admin`) — выполните `./manage.sh btrfs-fix` (перепишет файлы через `cp --reflink=never` в новый `+C` inode, оригинал не удаляется до проверки размера).
4. **Раздел смонтирован с `compress-force=zstd`** — помните: `btrfs property set ... compression none` при этом **игнорируется**; спасает только `chattr +C` (скрипты выставляют его автоматически).
5. **Не дефрагментируйте `/home/admin/models`** (`btrfs filesystem defrag -r` **включает** сжатие обратно — режима «без сжатия» у defrag нет).
6. **Медленно качает с Hugging Face / обрывы** — `HF_ENDPOINT=https://hf-mirror.com ./scripts/download-model.sh --preset ornith`; докачка с места обрыва поддерживается (`.gguf.part`), повторный запуск безопасен.
7. **В системе есть встроенное видеоядро AMD (iGPU)** — посмотрите карты (`ls -l /sys/class/drm/card*/device/mem_info_vram_total`), укажите в `.env` индекс MI50 (`HIP_VISIBLE_DEVICES=0` или `1`) и выполните `./manage.sh restart`.
8. **Добавили вторую MI50** — раскомментируйте в `.env` `HIP_VISIBLE_DEVICES=0,1` и `STRATA_GPUS=0,1` (вся модель целиком поместится в 32 ГБ HBM2 двух карт, CPU не участвует), затем `./manage.sh restart`.
9. **Ошибка «недостаточно места» при скачивании** — проверьте `df -h /home/admin/models`; для мелких кастомных GGUF можно ослабить порог: `STRATA_MIN_DISK_GB=3 ./scripts/download-model.sh --repo ORG/REPO --file small.gguf`.
10. **Сервер отвечает, но агенты/панель получают 401** — сервер запущен с ключом, отличным от дефолта `1234`: укажите своё значение `STRATA_API_TOKEN` в настройках агента и во вкладке «Настройки» веба (пустое значение в стандартном Compose возвращает `1234`).
11. **`container ... is not connected to the network restrata_default` при рестарте** — старый
    контейнер ссылается на удалённую сеть (одноразовая миграция на `llm-net`). Начиная с этой
    версии `./manage.sh restart` сам убирает такой контейнер и пересоздаёт его; на старой версии
    помогало `docker rm -f restrata` перед рестартом.
11. **`no VRAM for the expert staging buffer (630 MiB): out of memory` и контейнер циклически перезапускается** — VRAM занята кем-то ещё: остался запущен прежний GPU-сервис (например, старый `gpt-oss`), рабочий стол на iGPU или другой контейнер. Найдите виновника (`rocm-smi` / `docker ps`), остановите его (`docker stop ...`) и уберите из автозапуска (`docker update --restart=no <имя>`), иначе после ребута он снова отнимет VRAM. Если виноват рабочий стол — верните `STRATA_VRAM_RESERVE_MIB=1024` (или уменьшите `STRATA_CONTEXT` до `65536`).
12. **В логах `engine priority: nice +5 (built-in Radeon graphics ...)`** — это не ошибка: движок заметил iGPU и просто вежливо уступил ему приоритет CPU. На сервере без монитора можно отключить: `STRATA_ENGINE_NICE=0` в `.env`.
13. **`disk-check` прочитал сотни МБ при первом запросе** — первый запрос после старта может подчитывать служебные данные (импорты Python, прогрев), поэтому скрипт делает **прогревочный + измеряемый** запросы и меряет только второй. Если и второй замер большой — смотрите вывод строк лога движка (появится ниже итога) и `VmLck` процесса `strata-poly`: при `VmLck < 1 GiB` mlock не сработал из-за нехватки свободной RAM — закройте тяжёлые приложения (`free -h`), при необходимости уменьшите `STRATA_CONV_CACHE_MIB` и сделайте `./manage.sh restart`. Единичные **десятки МиБ** во втором замере — это фоновый шум хоста (рабочий стол, Docker, журналы), а не веса: скрипт печатает разбивку по устройствам, и чтение весов выглядело бы как сотни МиБ–ГиБ за запрос.
14. **В старых версиях `manage.sh` (до коммита с fix) `status` показывал `Name: docker-init, VmLck: 0 kB`** — это был баг поиска PID (`pgrep -f` матчил bootstrap-скрипт PID 1, а не движок). Обновитесь: `git pull && ./manage.sh restart` не требуется, достаточно обновить скрипт.
15. **GUI-клиент в другом Docker-контейнере пишет `could not reach http://127.0.0.1:8085/v1/models`** — `127.0.0.1` внутри контейнера клиента указывает на сам клиент. Подключите его контейнер к сети `restrata_default` и используйте `http://restrata:8085/v1` (см. §7.5). Также проверьте протокол клиента и доступность нужного API в установленной версии.

---

## 13. Вентиляторы: турбина GPU и вентиляторы материнской платы

Что доступно и где:

| Что | Контролирует | Где видно | Где управляется |
|---|---|---|---|
| Турбина MI50 | SMU карты (amdgpu hwmon) | родной веб :8085 (блок «Система»), `fan-status` | `./manage.sh fan-gpu`, кривая §13.2 |
| Вентиляторы платы | Super I/O чип (nct6775/it87) или BMC | родной веб :8085 (блок «Система»), `fan-status` | **только хост**: fancontrol / IPMI §13.3–13.4 |

sysfs hwmon — общая для хоста и контейнера (это вид ядра, а не файловая система хоста), поэтому
писатель в контейнере видит все RPM без привилегий (hwmon — общий вид ядра). Но **записывать** pwm из контейнера нельзя, а модули
ядра подгружаются только на хосте — управление делается на хосте, мониторинг — в дашборде.

### 13.1 Что есть на вашей системе

```bash
./manage.sh fan-status
```

Печатает по каждому чипу: температуры, RPM, pwm (0-255), режим (авто/ручной).
Разбор вывода:
- **`[GPU] amdgpu` с `pwm1`** — турбиной можно управлять (см. §13.2).
- **`[GPU] amdgpu` без `pwm1`** — у VBIOS карты нет fan-таблицы (частый случай MI50, §13.2).
- **`[плата] nct6775/it87...`** — вентиляторы материнки видны и ими управляет хост (§13.3).
- Блок **IPMI** — если стоит `ipmitool` и есть BMC (серверная плата, §13.4).

### 13.2 Турбина MI50

Ручной режим (255 = 100%, управляет ядро amdgpu, действует до перезагрузки):

```bash
./manage.sh fan-gpu 70     # ~70% — постоянные обороты
./manage.sh fan-gpu auto   # вернуть авто-кривую VBIOS
```

Кривая оборотов по температуре — демон на хосте (авто-кривая VBIOS у MI50 обычно ленивая и
начинает разгонять турбину только при ~60-70°C):

```bash
sudo cp scripts/gpu-fan-curve.sh /usr/local/sbin/ && sudo chmod +x /usr/local/sbin/gpu-fan-curve.sh
sudo cp scripts/gpu-fan-curve.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now gpu-fan-curve
journalctl -u gpu-fan-curve -f          # живой вывод: температура -> проценты
# своя кривая (t°C:обороты%, между точками линейная интерполяция):
sudo systemctl edit gpu-fan-curve       # [Service] Environment=STRATA_GPU_FAN_CURVE='45:35,60:55,70:75,80:95,85:100'
```

Демон завершается с возвратом авто-кривой по SIGTERM; если температура недоступна ~1 минуту —
fail-safe (авто + выход, systemd поднимет снова). После `kill -9` турбина останется в ручном
режиме на последнем значении: `./manage.sh fan-gpu auto`.

Нюансы MI50, о которых стоит знать:
- **VBIOS-версии различаются.** У части карт VBIOS вообще без fan-таблицы (`pwm1` отсутствует) —
  тогда управлять турбиной средствами драйвера нельзя. У карт с чужим VBIOS (например, перешитым
  с Radeon VII) датчик оборотов может врать и сбивать авто-режим платы — фиксированные обороты
  (`fan-gpu 65` или кривая) обычно надёжнее авто.
- **Пассивные карты (без турбины).** На PCB есть **непопаянный** разъём вентилятора: 12 В и GND
  идут на него напрямую с PCIe-питания, PWM-цепь не распаяна. Любой самодельный вентилятор на
  таком разъёме крутится на 100% всегда — это железо, не софт. Путь к управлению: распаять
  недостающие компоненты + VBIOS от Radeon V420 (выходил с вентилятором), либо DC-кулер/обдув
  корпусными вентиляторами (они регулируются через §13.3/§13.4).
- `rocm-smi --showfan` / `--setfan 65` — то же самое через утилиту ROCm (если она есть в вашей
  установке); мы используем sysfs напрямую, потому что он есть всегда, где есть amdgpu.

### 13.3 Материнка обычная (без BMC: AM4/ITX, Z/B/X-чипсеты)

Вентиляторами управляет Super I/O чип (Nuvoton `nct67xx`, ITE `it87xx`, Fintek...). Драйвер
подгружается **на хосте**:

```bash
sudo apt install lm-sensors
sudo sensors-detect --auto      # ответить YES; в конце скажет, какой модуль нужен
sudo modprobe nct6775           # или it87 (иногда: sudo modprobe it87 force_id=0x8620)
# проверить: sensors показывает fan1/fan2... и rpm
```

Настроить кривые и запустить как сервис:

```bash
sudo pwmconfig                  # интерактивно: определит, какой pwm крутит какой вентилятор
sudo systemctl enable --now fancontrol
```

В BIOS некоторых плат надо выставить режим разъёма **PWM** (4-pin) или **DC** (3-pin) — иначе
вентилятор крутится на 100% и rpm не читается. После `modprobe` RPM появятся и в дашборде
(:8085, вкладка **«Монитор»** — «Вентиляторы платы») — данные видны из контейнера без привилегий.

### 13.4 Материнка серверная (BMC: Supermicro, ASRock Rack и т.п.)

Обороты регулирует BMC — управлять им удобно через `ipmitool`:

```bash
sudo apt install ipmitool
ipmitool sensor | grep -i fan        # RPM всех вентиляторов
sudo ipmitool raw 0x30 0x45 0x01 0x01      # профиль "Full" — разрешает ручные обороты
sudo ipmitool raw 0x30 0x70 0x66 0x01 0x00 0x3C   # зона CPU: 60 (0x3C)
sudo ipmitool raw 0x30 0x70 0x66 0x01 0x01 0x3C   # зона периферии: 60
# 0x00=зона CPU, 0x01=периферия; последний байт: 0x00-0x64 = 0-100%
sudo ipmitool raw 0x30 0x45 0x01 0x02      # обратно в "Standard" (авто)
```

⚠️ После профиля **Full** BMC перестаёт повышать обороты при перегреве — держите вручную заданные
обороты достаточно высокими (40-60%) и следите за температурами в дашборде, либо верните `0x02`.
Точная семантика raw-команд зависит от поколения платы (X9/X10/X11 — команды выше; у ASRock Rack
ASMB8/9 — другие, ищите по модели платы).

### 13.5 Дашборд

- Карточка **«Турбина GPU»**: RPM, % PWM, режим (авто/ручной).
- Таблица **«Вентиляторы платы»**: RPM и PWM по каналам каждого чипа.
- Алерты: GPU > 80°C (подсказка поднять обороты), турбина 0 RPM при > 60°C (разъём/подшипник).

### 13.6 Что сделано «как в OCCT» — и что у OCCT внутри

OCCT (ocbase.com) закрыт: исходников нет. Его GitHub-организация `OCCT-System-Test`
содержит единственный репозиторий `.github` с README — кода там нет, поэтому «посмотреть,
как у них реализовано» можно только по поведению программы и истории версий:

- Мониторинг OCCT исторически подключался к сторонним монитора́м (MBM5, SpeedFan, Everest),
  затем встроил HWMonitor (CPUID) + CPU-Z SDK — это **Windows-стек с драйвером ядра**.
  Универсального механизма чтения вентиляторов в Linux не существует: любой инструмент
  (lm-sensors, node_exporter, наш агент) читает тот же hwmon sysfs — §13.3. Т.е. способ
  получения данных у нас тот же, что был бы у OCCT на Linux; оттуда переносить нечего.
- **Управления вентиляторами у OCCT нет вообще** — только графики и аварийный порог.
  Управление делается средствами ядра/driver API: у нас это `fan-gpu`/кривая (§13.2),
  fancontrol (§13.3) и IPMI (§13.4).

Из мониторинг-подхода OCCT взято в дашборд:

1. **Графики температура/обороты во время нагрузки** (карточка «Турбина GPU», окно ~20 мин,
   красные бары ≥84°C) — аналог графиков OCCT, где видно, как система идёт от idle к нагрузке.
2. **Экспорт журнала в CSV** («скачать отчёт CSV» в карточке) — аналог сохраняемого OCCT
   тестового отчёта: скачайте после прогона и приложите к разбору/issue.
3. **Порог температуры с реакцией**: OCCT останавливает тест при превышении порога; дашборд
   останавливать генерацию не может, поэтому при ≥84°C он поднимает красный алерт
   (при ≥80°C — жёлтый с подсказкой про обороты).


---

## 14. Панель «Система» внутри родного веба :8085

Отдельного веба/порта/контейнера НЕТ: блок «Система · restrata (MI50)» встроен в родную
страницу ReStrata (вкладка **«Монитор»**) и раздаётся тем же сервером :8085.
Кнопки родного веба («Выгрузить», выбор модели, темы) остаются как были.

Вкладки веба после web-patch:

- **Монитор** — системная панель с секциями «Движок / GPU / Хост / Диагностика /
  Запросы»: турбина (PWM % + кривая), CPU по ядрам, GPU edge/junction/mem, PCIe из
  sysfs, вентиляторы платы, диски, эксперты, алерты; рамки amber/red на проблемных
  карточках, тумблер «Компактно» (прячет карточки простоя).
- **Запросы** — встроенный API-монитор (бывшая внешняя страница `/api-monitor`):
  последние 100 запросов, промпты/ответы/тайминги, поиск и фильтры. Карточка «как
  включить», если `api_monitor` выключен. Отдельная страница `/api-monitor` тоже
  продолжает открываться (совместимость со старыми закладками).
- **Настройки** — API-ключ, язык, тема, параметры модели (перенесены из «О программе»).
- **О программе** — факты о модели/железе, API-эндпоинты, благодарность оригинальному
  проекту PolyStrata (simplexai-labs); брендинг заменён на ReStrata (заголовок, логотип,
  фавикон `favicon-restrata.svg`). Скрытые вкладки Images/Experts апстрима прячутся
  CSS — не удаляются: родной app.js дереферсит их по id.

Как устроено:

```
образ fastforsage/restrata-gfx906:latest
  serve/web/  ──(manage.sh web-patch: извлечение + правки)──▶  ./web-native/  ──монт──▶ serve/web
                                                               + panel.js, apimon.js  → /web/*.js
  metrics-writer (в контейнере, один вспомогательный процесс) ──раз в 2 с──▶ /web/panel-data.js
  server.py :8085 ── раздаёт и страницу, и файлы как обычную статику
```

- `./manage.sh start/restart` перед `compose up` сам извлекает `serve/web` из образа в
  `./web-native/` (повторно при обновлении образа — по метке `.image-id`) и запускает
  `scripts/patch-native-web.py` (идемпотентно: брендинг, вкладка «Запросы», вкладка
  «Настройки», вкладка «Модели», вкладка «Замеры» (`scripts/benchmark.js`), благодарность
  в About, локали, теги `<script src="web/panel.js">`, `<script src="web/apimon.js">` и
  `<script src="web/benchmark.js">`). Подключение — через `docker-compose.web.yml`,
  автоматически.
- `scripts/metrics-writer.py` — единственный вспомогательный процесс внутри контейнера
  (запускается bootstrap'ом, переживает exec как ребёнок server.py): раз в 2 с пишет
  `panel-data.js` = `window.PANEL_DATA = {...}` — GPU (VRAM/°C/Вт), турбина и вентиляторы
  платы (hwmon), диски (IOPS/МиБ-с/%util, методика OCCT Disk Test), RAM/loadavg, swap
  движка, раскладка 10 496 экспертов, ток/с и expert cache hit из лога.
- `scripts/panel.js` рисует карточки/таблицы/алерты в стиле родной темы (вкладка
  «Монитор») и страхует роутер вкладок. `scripts/apimon.js` — встроенный API-монитор
  (вкладка «Запросы»; тот же ключ и тема, что у родного веба). Данные забираются
  перезагрузкой `web/panel-data.js` и запросами к родным эндпоинтам
  (`/api/requests`, `/v1/status`) — никаких прокси и новых эндпоинтов.

После обновления образа (`./manage.sh pull`) панель пере-вшивается автоматически при
следующем restart, либо вручную:

```bash
./manage.sh web-patch      # извлечь serve/web из нового образа и обновить panel.js/apimon.js
./manage.sh restart
```

Ручной запуск patcher'а (без docker): `python3 scripts/patch-native-web.py ./web-native`.

### Диагностика скорости в веб-мониторе

Во время генерации карточка показывает живую скорость из `/metrics`, если сервер её
передаёт; после запроса — показатели последнего запроса из журнала. Если живой
показатель отсутствует, отображается последний известный, а не оценка текущей скорости.

На хосте в каталоге проекта после получения исправлений выполните:

```bash
./manage.sh restart       # обновляет web-native и перезапускает metrics-writer
./manage.sh status
# Выполните запрос и затем проверьте журнал сервисов и последние строки движка:
docker logs --tail 250 restrata 2>&1 | grep -E 'metrics-writer|patch-server|cannot write done'
docker exec restrata sh -c 'tail -n 30 "${STRATA_LOG:-/data/strata.log}"'
docker exec restrata sh -c 'ls -l /workspace/terminal/serve/web/panel-data.js; tail -c 2000 /workspace/terminal/serve/web/panel-data.js'
```

Обновите страницу без кэша. В `panel-data.js` поле `ts` должно меняться примерно
каждые 2 секунды, `strata.done_count` — расти после завершённых запросов, а
`decode_tps` / `prefill_tps` — заполняться при наличии соответствующих строк в логе.
`done:` появляется только после завершения запроса; prefill зависит от наличия
сводки движка. Если счётчик не растёт, проверьте сообщения `done→log` при запуске,
ошибки записи и путь `STRATA_LOG`. Если файл обновляется, но live-скорости нет,
проверьте доступность `/metrics` в сетевой диагностике браузера и сохранённый
API-ключ. Не публикуйте ключи и тексты запросов из логов.

### Inkling 2 Mini: токенизатор и проверка на MI50

Inkling 2 Mini — экспериментальный пресет, а не проверенная на стенде модель.
Закреплённый PolyStrata включает `inkling2` в `strata-poly` и поддерживает его
pre-tokenizer; в `gfx906-restrata.patch` есть адаптация нескольких HIP-веток Inkling.
Флаг `STRATA_BUILD_INKLING=OFF` отключает отдельный движок `strata-inkling`,
а не код Inkling в `strata-poly`. Это не подтверждает корректность вычислений,
скорость, работу IQ4_NL или контекста на нашей MI50 — их ещё предстоит проверить.
Не включайте неподтверждённые оптимизации только по названию флага.

После обновления репозитория и `./manage.sh restart` откройте веб-список загрузок:
скачанный пресет с существующим конфигом и отсутствующим `vocab.json` автоматически
повторит извлечение в фоне (при ошибке — не чаще раза в минуту). Скачивать GGUF
заново не нужно. Проверка, не раскрывающая содержимое токенизатора:

```bash
docker logs --tail 200 restrata 2>&1 | grep -iE 'inkling|tokeniz|downloader'
docker exec restrata sh -c 'find /data/packs/inkling-2-mini-iq4_nl -name vocab.json -print'
```

Правильный путь для стандартного конфига —
`/data/packs/inkling-2-mini-iq4_nl/tokenizer/vocab.json`. Старый ошибочный вложенный
каталог `tokenizer/tokenizer` удалять не обязательно: исправленный загрузчик
создаст файлы по пути из существующего конфига. Проверьте в вебе, что модель
доступна к загрузке, затем начните с короткого контекста и запроса; замерьте
качество, память и скорость на MI50. Если модель не запускается, сохраните вывод
`./manage.sh logs` и сообщение загрузчика; не публикуйте ключи и текст запросов.


## 15. Веб-диагностика и экспериментальная Nemotron

Вкладка **«Замеры» → «Все тесты»** запускает фиксированные синтетические GPU-тесты и, только если загружена Nemotron, короткие API/рассуждения. Лог обновляется по ходу, его можно скопировать или остановить проверку. Скрипты модели и вызовы инструментов не исполняются. Проверки конкурируют с моделью за GPU и используют временный разреженный GGUF; при нехватке ресурсов возможна ошибка. Отчёт перед отправкой проверьте: ответы могут содержать данные запроса. Другую модель диагностика автоматически не запускает.

Пресет Nemotron 3.5 Lightning Q4_0 в экспериментальной сборке создаёт отдельный конфиг: 8192 токена, FP16 KV, один токен prefill, без MTP и графов. Новая версия мигрирует ранее созданный **неизменённый** стандартный конфиг 512 → 8192; изменённые пользователем конфиги не переписываются. Чтобы применить новый конфиг, дождитесь его регистрации в разделе «Модели», выгрузите модель и загрузите заново. Оставьте достаточный запас VRAM: кэш подбирается по свободной памяти, но оценка не гарантирует размещение.

Пользователь сообщил короткие ответы на Radeon Pro VII; в сборке `webdiag-13db443` длинный запрос упал с `Nemotron MoE run: invalid argument`. `webdiag-fc23e63` устраняет один возможный источник и показывает фазу/слой/позицию при повторной ошибке, но его реальная GPU-проверка не подтверждена. После ошибки слоя **выгрузите модель** перед повтором: latch предотвращает использование возможного повреждённого состояния, а не откатывает его. Не считать короткий запуск подтверждением 8K, logits, tool calling или стабильности. Если ошибка потокового запроса возникает после начала ответа, она теперь отражается в отчёте.

Состояние экспериментальных изолированных образов не равно состоянию `latest`. Команда `./manage.sh pull` работает с Compose по умолчанию (`latest`), а не с внешним `-f` override. При использовании собственного override всегда указывайте оба файла Compose и перед обновлением проверяйте тег образа. Обычные `./manage.sh pull`/`restart` не учитывают произвольный override и могут вернуть `latest`. Для подробностей — [план Nemotron](docs/NEMOTRON-PLAN.md), [архитектура](docs/ARCHITECTURE.md), [адаптеры](docs/MODEL-ADAPTERS.md).
