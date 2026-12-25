<div align="center">

# restrata-gfx906

**[PolyStrata](https://github.com/simplexai-labs/PolyStrata) (`strata-poly`), пересобранный под AMD `gfx906` —
Instinct MI50 / MI60 / Radeon VII (wave64, Vega 20)**
поверх патченного ROCm 10.1 от [mixa3607](https://github.com/mixa3607/ML-gfx906)

[![CI](https://github.com/fastforsage/restrata/actions/workflows/build.yml/badge.svg)](https://github.com/fastforsage/restrata/actions/workflows/build.yml)
[![Docker Hub](https://img.shields.io/docker/pulls/fastforsage/restrata-gfx906?logo=docker&label=pulls)](https://hub.docker.com/r/fastforsage/restrata-gfx906)
[![Docker Image](https://img.shields.io/badge/image-fastforsage%2Frestrata--gfx906%3Alatest-2496ED?logo=docker)](https://hub.docker.com/r/fastforsage/restrata-gfx906)
[![Docs](https://img.shields.io/badge/%D0%B4%D0%BE%D0%BA%D1%83%D0%BC%D0%B5%D0%BD%D1%82%D0%B0%D1%86%D0%B8%D1%8F-INSTALL.md-green)](./INSTALL.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)

Локальный запуск поддерживаемых GGUF на gfx906, агентные API **OpenAI `/v1/chat/completions`** и **Anthropic `/v1/messages`** в одном контейнере.

</div>

---

## Что это

**restrata-gfx906** — self-hosted LLM-сервер, возвращающий вторую жизнь картам AMD
Vega 20 (Instinct MI50/MI60, Radeon VII): движок, агентные API и веб-интерфейс
работают в контейнере. Требования к памяти и совместимость зависят от модели;
ROCm userspace на хосте не требуется.

- 🚀 **Гибридное размещение** — для поддерживаемых MoE-движков эксперты могут размещаться в VRAM и RAM. Не все адаптеры используют этот механизм; отсутствие чтений с диска нужно измерять для конкретной конфигурации;
- 🤖 **Два агентных API из коробки** — OpenAI `/v1/chat/completions` и Anthropic `/v1/messages` (Claude Code, Roo, Cline, OpenCode, Aider);
- 🌐 **Веб на 10 языках** — «Монитор» (метрики в реальном времени: decode/prefill/hit, эксперты, вентиляторы), «Модели» (менеджер + качалка Hugging Face + регистрация скачанного), «Замеры» (бенчмарк);
- 📦 **14 пресетов моделей** — от проверенных до совместимых (Qwen3.6, Gemma 4 abliterated, Flint, Qwopus3.6, Inkling 2 Mini, PPLX 27B…);
- 📏 **Культура честных замеров** — A/B-стенды (`ab-prefill.sh`, §10), perf-check, вердикты только с подтверждённым env;
- 🔧 **Одна команда управления** — `./manage.sh status|test|switch|logs…`.

Подробнее об устройстве: **[docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)** ·
хронология: **[docs/HISTORY.md](./docs/HISTORY.md)**.

## Исторические замеры Ornith на стенде 16 ГБ VRAM + 32 ГБ RAM

Это результаты прежней конфигурации, не гарантия скорости текущего образа, другого GPU или модели. Для сравнения нужны одинаковые промпты, настройки, прогрев и отдельные замеры prefill/decode.

Модель `Ornith-1.5-35B-A3B-APEX-MTP-I-Quality` (23.7 ГБ), 128K контекста, `--kv q8_0`, `--lock-experts`:

| Метрика | Значение |
|---|---|
| Скорость генерации (движок) | **58.8–62.2 ток/с** |
| Эффективная скорость (с сетью/prefill) | **43 холодный → 55–57 ток/с** |
| Попадания в эксперт-кэш VRAM | **94–96%** |
| Загрузка модели | **3.6–6.3 с** |
| Контекст | **131 072 токена** (KV в `q8_0` ≈ 1.7 ГБ VRAM) |
| Экспертов в VRAM / в залоченной RAM / на диске | **5452 + 5044 / 10 496 / 0** |
| `VmLck` (mlock экспертов в RAM) | ~10.6 ГБ, `VmSwap: 0 kB` |
| Чтение с диска за запрос | **фоновый шум хоста, веса — 0 Б/с** |

## Как веса укладываются в память

```text
┌────────────── MI50 16 ГБ HBM2 ──────────────┐   ┌──────────── 32 ГБ системной RAM ────────────┐
│ dense-слои + KV 128K (q8_0)       ~4.4 ГБ   │   │ остальные 5044 экспертов (mlock)  ~10.6 ГБ  │
│ 5452 горячих эксперта             ~10.0 ГБ  │   │ кэш диалогов/субагентов            до 4 ГБ  │
│ резерв (STRATA_VRAM_RESERVE_MIB)   774 МиБ  │   │ Linux + Docker + сервер            ~4.5 ГБ  │
└─────────────────────────────────────────────┘   └─────────────────────────────────────────────┘
                    SSD/NVMe во время генерации: 0 Б/с  (mlock запрещает вытеснение на своп/диск)
```

Пример ниже относится к прежней конфигурации Ornith, а не к Nemotron или каждой модели. В той конфигурации горячие эксперты (по профилю `expert-profile.txt`, который копится под ваш код)
живут в HBM2, остальные запираются в RAM через `--lock-experts`. Профилирование, mlock и размещение зависят от движка и настроек; проверяйте их фактически.

## Быстрый старт «в одну команду»

Подготовьте несжатую папку для весов (на Btrfs обязателен `chattr +C` — скрипт сделает сам) и запустите:

```bash
git clone https://github.com/fastforsage/restrata.git
cd restrata
./install.sh          # проверит /dev/kfd и Docker, скачает модель и образ, запустит и протестирует
```

*(Зеркало при медленной загрузке: `HF_ENDPOINT=https://hf-mirror.com ./install.sh`. Другая модель: `./install.sh --preset nail`.)*

> **Безопасность:** стандартный `.env` открывает порт на всех интерфейсах с ключом `1234`. До предоставления сетевого доступа задайте свой непустой `STRATA_API_TOKEN`, ограничьте `STRATA_BIND_HOST` и настройте firewall. Пустое значение в стандартном Compose возвращает ключ `1234`. Подробнее — [INSTALL.md](INSTALL.md).

### Ручной вариант

```bash
mkdir -p ~/models && chattr +C ~/models 2>/dev/null   # на Btrfs — до записи файлов!
cp .env.example .env
./scripts/download-model.sh --preset ornith --dir ~/models
docker compose --env-file .env -f docker-compose.run.yml up -d
```

После старта:
- **Web UI**: `http://<IP_хоста>:8085/` · **монитор запросов**: `/api-monitor` · **health**: `/health`
- **OpenAI API**: `http://<IP_хоста>:8085/v1` · **Anthropic API (Claude Code)**: `http://<IP_хоста>:8085`

## Управление (`./manage.sh`)

| Команда | Что делает |
|---|---|
| `status` | контейнер, `/health`, VRAM из sysfs, `VmLck` движка, флаги Btrfs |
| `test` | тестовый запрос на русском + замер ток/с |
| `disk-check` | прогрев + измеряемый запрос, разбивка чтений по устройствам, swap, строки лога движка |
| `btrfs-check` / `btrfs-fix` | проверка/починка отсутствия сжатия и CoW на весах |
| `models` / `switch <пресет\|файл>` | список моделей / докачать и переключить |
| `logs` · `start` · `stop` · `restart` · `pull` | повседневная жизнь сервиса |

## Исторические наблюдения для моделей 256/256 + MTP

Оценки русского ниже — субъективные исторические наблюдения, не бенчмарк и не гарантия совместимости текущего образа.

| Пресет | Модель | Файл | Размер | Русский | Сильная сторона |
|---|---|---|---|---|---|
| `ornith` ⭐ | Ornith-1.5-35B-A3B-APEX-MTP | `APEX-MTP-I-Quality` | 23.7 ГБ | 8.5–9/10 | эталон движка, ровный баланс |
| `nail` | Nail-Qwen3.6-35B-A3B-MTP | `UD-Q4_K_XL` | 22.9 ГБ | **10/10** | родные 201-язычные веса Qwen3.6 |
| `kat` | KAT-Coder-V2.5-Dev-APEX-MTP | `I-Balanced` | 26.2 ГБ | 9/10 | RL-агент для задач программирования |
| `tiel` | Tiel-Coder-35B-A3B-MTP | `UD-Q4_K_XL` | 22.7 ГБ | 7.5–8/10 | модель для задач программирования |

Переключение: `./manage.sh switch nail` (докачает при необходимости и перезапустит). Хотите сравнить с **основным** движком Strata (образ `xxdoman/strata-mi50`, другой prefill-стек) — готов A/B-стенд: [`INSTALL.md §10`](./INSTALL.md#10-ab-тест-основной-движок-strata-образ-xxdomanstrata-mi50) + `docker-compose.ab-xxdoman.yml`.

> ⚠️ В некоторых сборках с `REAP` удалена часть экспертов; состав и качество зависят от конкретного файла
> проверяйте качество для своего сценария.

## Подключение агентов (шпаргалка)

```bash
# Claude Code CLI (нативный Anthropic-протокол, без прокси):
export ANTHROPIC_BASE_URL="http://<IP_хоста>:8085"
export ANTHROPIC_API_KEY="<STRATA_API_TOKEN>"
claude
```

**Roo Code / Kilo Code / Cline**: Provider `OpenAI Compatible` · Base URL `http://<IP_хоста>:8085/v1` ·
API Key — значение `STRATA_API_TOKEN` · Model `ornith-1.5-35b-a3b-apex-mtp-i-quality` · Context `131072` · Temp `0.6`.
**OpenCode** и **Aider** — примеры конфигов в [INSTALL.md §7](./INSTALL.md#7-подключение-кодинг-агентов-roo-code-kilo-code-cline-claude-code-opencode-aider).

Для `Ornith` добавьте в Custom Instructions: *«Пиши по-русски; в `<think>` план сжато (2–4 пункта) и сразу к инструментам»*.

## Архитектура

Один контейнер: **ROCm 10.1** (mixa3607) → **HIP-сборка `strata-poly`** (патчи `gfx906`) →
**`server.py`** (OpenAI + Anthropic API) → **нативный веб + инъекции** (`panel.js`,
`restrata-models.js`, `benchmark.js`) → **сервисы** (`metrics-writer`, `downloader`,
`startup-watcher`). Веса в `/models` (Btrfs `+C`), конфиги моделей в `/work`, логи в `/data`.

```text
клиент → :8085 server.py → strata-poly (размещение зависит от модели) → ответ
                └→ /data/strata.log → metrics-writer → панель «Монитор» (2 с)
```

Слои, потоки данных, тома и env-контракты — в **[docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)**.

## Что сделано

- ✅ **Фундамент**: сборка `strata-poly` под `gfx906`, CI (build → smoke → Docker Hub), turnkey `install.sh`/`manage.sh`, Btrfs `+C`-хелперы, докачка без кэша;
- ✅ **Производительность**: тюнинги gfx906, staged-tiles префил, тюнер форм rocBLAS (`§9.7`, `poly-tune.sh`), huge pages, `--lock-experts --expert-swaps 16`;
- ✅ **A/B-вердикты**: `STREAM_STAGE=1` ✓, `ROUTE_TAIL_SKIP=7` ✓, `CONV_CACHE` отклонён; ветка llama.cpp/Vulkan исследована и закрыта — остаёмся на HIP/rocBLAS;
- ✅ **Веб-платформа**: Монитор с hero-метриками и сегмент-баром экспертов, Модели (менеджер load/unload/delete + качалка + **авторегистрация скачанного**), Замеры, локализация на 10 языков;
- ✅ **Наблюдаемость**: done-строки в `/data/strata.log` (патчер `done→log`), счётчики запросов/вытеснений, decode/prefill/hit в панели, строка итогового старта;
- ✅ **Каталог**: 14 пресетов (downloader API + shell-кейсы), включая `qwopus` (Qwopus3.6 APEX-MTP), `inkling` (Inkling 2 Mini) и `pplx` (Perplexity PPLX 27B — скачивается на смок перед адаптацией arch qwen35); неиспользуемые пресеты из каталога убраны.

## Состояние моделей и диагностики

| Семейство | Состояние |
|---|---|
| Ornith / Qwen3.6 / KAT / Tiel | Исторически проверенные конфигурации; приведённые выше цифры не универсальны. |
| Flint, Gemma 4, Qwen3.5/Qwen4, PPLX, Inkling и другие пресеты | Наличие пресета или кода движка не подтверждает работу конкретного GGUF, кванта или устройства. См. [адаптеры](docs/MODEL-ADAPTERS.md). |
| Granite 4 | Экспериментальный gfx906-адаптер; результаты приёмки и ограничения — в [адаптерах](docs/MODEL-ADAPTERS.md). Не считать готовым по одной сборке. |
| **Nemotron 3.5 Lightning Q4_0** | Экспериментальный opt-in. Пользователь сообщил реальный запуск и короткие ответы на Radeon Pro VII; длинный запрос в `webdiag-13db443` завершился ошибкой. `webdiag-fc23e63` исправляет один возможный источник и улучшает диагностику, но на GPU пользователя ещё не проверен. 8K, точность logits, lifecycle и скорость не приняты. [План и результаты](docs/NEMOTRON-PLAN.md). |

В разделе **«Замеры» → «Все тесты»** доступны синтетические GPU-проверки и проверки уже загруженной Nemotron с копируемым поэтапным отчётом. Инструменты модели не выполняются. GPU-тесты используют ресурсы и не доказывают корректность реального инференса; неуспешные и пропущенные проверки нужно читать отдельно. Тесты API пропускаются, если Nemotron не загружена: другая модель автоматически не запускается. Подробнее — [INSTALL.md](INSTALL.md#15-веб-диагностика-и-экспериментальная-nemotron).

Приоритеты: [ROADMAP.md](docs/ROADMAP.md). Снимки VRAM — не пики; данные и скорость нужно измерять на своём устройстве.

## Хронология (кратко)

| Дата | Этап |
|---|---|
| 30.11.2026 | Фундамент: сборка gfx906, CI, install/manage, Btrfs, тюнинги, A/B-стенд |
| 01–02.12.2026 | Рычаги mixa3607; веб-волна: «Модели», качалка, i18n ×10, apimon, +9 пресетов |
| 03.12.2026 | Huge pages, A/B-стенд префила `ab-prefill.sh` |
| 06–07.12.2026 | Тюнер rocBLAS (§9.7), диагностика, исследование Vulkan (закрыто) |
| 08.12.2026 | Вкладка «Замеры», журнал done→log + метрики, hero-Монитор, пресеты qwopus/inkling, авторегистрация моделей |

Полная версия с PR-вехами: **[docs/HISTORY.md](./docs/HISTORY.md)**.

## Требования и подробности

- **Железо**: gfx906 (MI50/MI60/Radeon VII; объём VRAM зависит от карты), рекомендуемые RAM и VRAM зависят от GGUF, Linux с `amdgpu` (`/dev/kfd`, `/dev/dri`), Docker + Compose v2. ROCm на хосте **не нужен** — всё в образе.
- **Диск**: ~40 ГБ (модель + образ). Btrfs-хостам — про `chattr +C` и почему это важно: [INSTALL.md §1](./INSTALL.md#1-как-распределится-память-и-почему-важен-chattr-c-на-btrfs).
- **Полное руководство** (установка, Btrfs, агенты, обновление, troubleshooting на 14 пунктов): **[INSTALL.md](./INSTALL.md)**.

## Сборка из исходников

```bash
./build.sh                          # Docker multi-stage, GPU не требуется
```
CI (`.github/workflows/build.yml`) запускает host-тесты, собирает образ gfx906 и делает container smoke без GPU. Push в `main`/`master` при наличии секретов публикует `latest` и SHA-тег; `arena/*` при обычном push не публикует образ. Явный `workflow_dispatch` с `publish_diagnostic=true` публикует изолированный `webdiag-<sha>`, не заменяя `latest`. Успешная сборка не равна проверке инференса на GPU. Фактическую версию и тег развёрнутого контейнера проверяйте отдельно.

## Структура репозитория

```text
install.sh · manage.sh          # установка «под ключ» и повседневное управление
entrypoint.sh                   # старт контейнера: токенизатор → конфиг → патчи → сервисы
Dockerfile · build.sh           # multi-stage поверх mixa3607/rocm-gfx906:10.1-complete
docker-compose.run.yml          # готовый Compose (веб-патчи, качалка, метрики)
gfx906-restrata.patch           # патч wave64/gfx906 (CMake, hip_compat, v_dot4_i32_i8)
poly-rocblas-gemm.patch · poly-tuning.patch · poly-tune.sh   # тюнер rocBLAS (§9.7)
scripts/
  download-model.sh             # докачка GGUF напрямую в +C-каталог (SHA-256)
  downloader.py                 # сервис качалки :8091 + регистрация скачанных моделей
  btrfs-helper.sh               # +C / NODATACOW / compression=none
  patch-server-downloads.py     # прокси качалки, delete, done→log — применяется при старте
  patch-native-web.py           # инъекция panel.js и i18n в нативный веб
  panel.js · restrata-models.js · benchmark.js · apimon.js   # вкладки веба
  metrics-writer.py             # /data/strata.log → panel-data.js каждые 2 с
  web_i18n_data.py              # локализация веба на 10 языков
  startup-watcher.py            # строка итогового времени старта в лог
dev/                            # смоуки и тесты: smoke-*.js, test-*.py
docs/                           # ARCHITECTURE.md, HISTORY.md
ab-prefill.sh · diag-rocblas.sh · setup-hugepages.sh · hugepages-diag.sh
.env.example · strata-tiel.json · INSTALL.md · LICENSE
.github/workflows/build.yml     # CI: сборка + smoke-тест + публикация в Docker Hub
```

## Благодарности

- [PolyStrata (SimplexAI Labs)](https://github.com/simplexai-labs/PolyStrata) — движок `strata-poly` с гибридной раскладкой экспертов VRAM+RAM и MTP;
- [mixa3607](https://github.com/mixa3607/ML-gfx906) — патченный ROCm 10.1 для `gfx906`;
- авторы моделей [mudler/Ornith-1.5](https://huggingface.co/mudler/Ornith-1.5-35B-A3B-APEX-MTP-GGUF), [peculiar-ragdoll](https://huggingface.co/peculiar-ragdoll) (Nail, Tiel), [Kwaipilot](https://huggingface.co/Kwaipilot/KAT-Coder-V2.5-Dev) / [gbuzhf](https://huggingface.co/gbuzhf) (KAT APEX-MTP GGUF), [mudler](https://huggingface.co/mudler) (Qwopus3.6 APEX-MTP), [ggml-org](https://huggingface.co/ggml-org/Inkling-2-Mini-GGUF) / [Thinking Machines Lab](https://thinkingmachines.ai/model-card/inkling-2-mini/) (Inkling 2 Mini).

## Лицензия

Проект распространяется под **[MIT](./LICENSE)** — см. [LICENSE](LICENSE).
Апстримы ([PolyStrata](https://github.com/simplexai-labs/PolyStrata),
[mixa3607/ML-gfx906](https://github.com/mixa3607/ML-gfx906)) — тоже MIT.
