# Архитектура restrata-gfx906

Один Docker-контейнер = LLM-сервер для устаревших AMD GPU (`gfx906`: MI50 / MI60 /
Radeon VII): HIP-движок `strata-poly`, агентные API, веб-интерфейс с монитором,
менеджером моделей, качалкой и бенчмарком — всё в одном процессе-стенде.

## Обзор слоёв

```mermaid
flowchart TB
    subgraph Host["Хост (Linux, amdgpu, Docker, Btrfs)"]
        MODELS[("/models — GGUF-веса<br/>+C, без сжатия")]
        DATA[("/data — логи, packs/<br/>токенизаторы, профили")]
        CFG[("/work — конфиги<br/>strata-*.json")]
    end

    subgraph Container["Контейнер restrata-gfx906"]
        subgraph Build["Сборка (Dockerfile multi-stage)"]
            ROCM["ROCm 10.1<br/>mixa3607/ML-gfx906"]
            POLY["strata-poly (PolyStrata)<br/>+ gfx906-restrata.patch<br/>+ poly-rocblas-gemm.patch"]
        end
        ENTRY["entrypoint.sh<br/>токенизатор → strata-auto.json<br/>→ патчи → сервисы"]
        SERVER["server.py (PolyStrata)<br/>/v1 · /v1/messages · /api/* · /health"]
        ENGINE["движок strata-poly<br/>--lock-experts --expert-swaps …"]
        subgraph Web["Веб :8085 (нативный + патч)"]
            MON["panel.js — Монитор<br/>hero, метрики, эксперты"]
            MODELS_UI["restrata-models.js — Модели<br/>менеджер + качалка"]
            BENCH["benchmark.js — Замеры"]
            I18N["web_i18n_data.py — 10 языков"]
        end
        subgraph Services["Сервисы контейнера"]
            MW["metrics-writer.py<br/>лог → panel-data.js (2 с)"]
            DL["downloader.py :8091<br/>HF-докачка + регистрация"]
            PW["patch-server-downloads.py<br/>proxy /api/downloads, delete, done→log"]
            SW["startup-watcher.py<br/>строка итогового старта"]
        end
    end

    CLIENT["Клиенты: Claude Code · Roo/Cline · OpenCode · curl"] --> SERVER
    SERVER --> ENGINE
    ENGINE --> DATA
    ENTRY --> SERVER
    ENTRY --> MW
    ENTRY --> DL
    PW --> SERVER
    MW -->|"panel-data.js"| MON
    MW --> BENCH
    DL --> MODELS
    MODELS_UI -->|"POST /api/models/load"| SERVER
    MODELS_UI -->|"/api/downloads (proxy)"| PW
    MON --> MODELS
```

## Слои

| Слой | Что это | Где |
|---|---|---|
| **База** | Патченный ROCm 10.1 для `gfx906` (wave64, Vega 20) | образ `mixa3607/rocm-gfx906:10.1-complete` |
| **Движок** | `strata-poly` — гибридная раскладка MoE: горячие эксперты в HBM2, остальные `mlock` в RAM, MTP-драфт | `Dockerfile` + `gfx906-restrata.patch` + `poly-rocblas-gemm.patch` + `poly-tuning.patch` |
| **Сервер** | `server.py` (PolyStrata): OpenAI `/v1/chat/completions`, Anthropic `/v1/messages`, `/api/models*`, `/api-monitor`, `/health` | апстрим `simplexai-labs/PolyStrata` + патчи `scripts/patch-server-downloads.py` |
| **Старт** | `entrypoint.sh`: выбор модели (`STRATA_MODEL`), извлечение токенизатора, генерация `strata-auto.json`, запуск патчей и сервисов | `entrypoint.sh` |
| **Веб** | Нативный интерфейс + инъекции: Монитор (`panel.js`), Модели с качалкой (`restrata-models.js`), Замеры (`benchmark.js`), локализация | `scripts/patch-native-web.py`, `scripts/*.js`, `scripts/web_i18n_data.py` |
| **Сервисы** | `metrics-writer` (метрики из лога каждые 2 с), `downloader` (HF-докачка, loopback `:8091`), `startup-watcher` (итог старта в лог) | `scripts/*.py` |
| **Оркестрация** | `install.sh` (под ключ), `manage.sh` (status/test/switch/logs…), `download-model.sh`, `ab-prefill.sh`, `poly-tune.sh`, `setup-hugepages.sh` | корень репозитория |

## Потоки данных

**Запрос генерации**
```text
клиент → :8085 server.py → движок strata-poly (VRAM+RAM, 0 Б/с диска) → ответ
                └→ /data/strata.log (done-строки дублирует патчер done→log)
                        └→ metrics-writer → panel-data.js → панель «Монитор»
```

**Скачивание модели**
```text
веб «Скачать модель» → POST /api/downloads (прокси) → downloader.py :8091
    → .gguf в /models (потоково, +C) → _ensure_model_config:
      /work/strata-<slug>.json + токенизатор → модель появляется в /api/models
    → веб: кнопка «Загрузить» → POST /api/models/load → переключение без рестарта
```

**Переключение модели**
```text
./manage.sh switch <пресет> → download-model.sh → .env (STRATA_MODEL)
    → restart → entrypoint: токенизатор + strata-auto.json → сервер поднимается
```

## Хранилище

| Том | Содержимое | Примечание |
|---|---|---|
| `/models` | `.gguf`-веса | Btrfs `+C` (NODATACOW) — веса никогда не сжимаются и не CoW-ятся |
| `/data` | `strata.log`, `packs/<slug>/` (токенизатор, expert-profile) | логи переживают рестарты |
| `/work` | `strata-*.json` — по конфигу на модель | «модель = конфиг»: `discover()` сканирует только их |

## Контракты окружения (ключевые)

| Переменная | Назначение |
|---|---|
| `STRATA_MODEL` | путь к активной модели (`/models/*.gguf`) |
| `STRATA_API_TOKEN` | ключ API (дефолт `1234`; пусто — без ключа) |
| `STRATA_EXTRA_ARGS` | доп. аргументы движка (сейчас `--lock-experts --expert-swaps 16`) |
| `STREAM_STAGE=1` | стадийный стриминг (принят A/B, busy 97–99 %) |
| `ROUTE_TAIL_SKIP=7` | глубина хвоста маршрутизации (принят A/B) |
| `STRATA_CONTEXT`, `STRATA_KV`, `STRATA_VRAM_RESERVE_MIB` | контекст, KV-квант, резерв VRAM |
| `STRATA_LOG` | файл лога для счётчиков панели |

## Принципы

1. **Ноль чтений с диска при генерации** — веса в RAM/VRAM, `mlock` против вытеснения.
2. **Один контейнер** — сервер, веб, сервисы и патчи запускает `entrypoint.sh`.
3. **Патчи поверх апстрима, не вилки** — правки в виде `scripts/patch-*.py`, применяемых при старте.
4. **Наблюдаемость из лога** — панель читает `/data/strata.log`, не лезет в движок.
5. **Честные замеры** — A/B только с env-подтверждением; непроверенное не попадает в «Проверенные модели».
