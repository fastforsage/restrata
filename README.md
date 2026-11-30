<div align="center">

# restrata-gfx906

**[PolyStrata](https://github.com/simplexai-labs/PolyStrata) (`strata-poly`), пересобранный под AMD `gfx906` —
Instinct MI50 / MI60 / Radeon VII (wave64, Vega 20)**
поверх патченного ROCm 10.1 от [mixa3607](https://github.com/mixa3607/ML-gfx906)

[![CI](https://github.com/fastforsage/restrata/actions/workflows/build.yml/badge.svg)](https://github.com/fastforsage/restrata/actions/workflows/build.yml)
[![Docker Hub](https://img.shields.io/docker/pulls/fastforsage/restrata-gfx906?logo=docker&label=pulls)](https://hub.docker.com/r/fastforsage/restrata-gfx906)
[![Docker Image](https://img.shields.io/badge/image-fastforsage%2Frestrata--gfx906%3Alatest-2496ED?logo=docker)](https://hub.docker.com/r/fastforsage/restrata-gfx906)
[![Docs](https://img.shields.io/badge/%D0%B4%D0%BE%D0%BA%D1%83%D0%BC%D0%B5%D0%BD%D1%82%D0%B0%D1%86%D0%B8%D1%8F-INSTALL.md-green)](./INSTALL.md)

MoE-модели 35B (Qwen3.6/Ornith/KAT/Tiel) **целиком в VRAM + RAM — 0 Б/с чтений с диска**,
**128K контекста**, агентные API **OpenAI `/v1/chat/completions`** и **Anthropic `/v1/messages`** в одном контейнере.

</div>

---

## Измеренная производительность (реальный стенд: 1× MI50 16 ГБ + 32 ГБ RAM)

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

Движок сам подбирает раскладку: горячие эксперты (по профилю `expert-profile.txt`, который копится под ваш код)
живут в HBM2, остальные запираются в RAM через `--lock-experts`. После 10–20 задач сделайте
`./manage.sh restart` — лучшие для вашего проекта эксперты переедут прямо в VRAM.

## Быстрый старт «в одну команду»

Подготовьте несжатую папку для весов (на Btrfs обязателен `chattr +C` — скрипт сделает сам) и запустите:

```bash
git clone https://github.com/fastforsage/restrata.git
cd restrata
./install.sh          # проверит /dev/kfd и Docker, скачает модель и образ, запустит и протестирует
```

*(Зеркало при медленной загрузке: `HF_ENDPOINT=https://hf-mirror.com ./install.sh`. Другая модель: `./install.sh --preset nail`.)*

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

## Проверенные модели (все — 256/256 экспертов + MTP, без REAP-обрезки)

| Пресет | Модель | Файл | Размер | Русский | Сильная сторона |
|---|---|---|---|---|---|
| `ornith` ⭐ | Ornith-1.5-35B-A3B-APEX-MTP | `APEX-MTP-I-Quality` | 23.7 ГБ | 8.5–9/10 | эталон движка, ровный баланс, SWE-bench Multilingual 71.4 |
| `nail` | Nail-Qwen3.6-35B-A3B-MTP | `UD-Q4_K_XL` | 22.9 ГБ | **10/10** | родные 201-язычные веса Qwen3.6 |
| `kat` | KAT-Coder-V2.5-Dev-APEX-MTP | `I-Balanced` | 26.2 ГБ | 9/10 | RL-агент, брак tool-calls 0.28% |
| `tiel` | Tiel-Coder-35B-A3B-MTP | `UD-Q4_K_XL` | 22.7 ГБ | 7.5–8/10 | лидер SWE-bench Live (48%), максимум скорости |

Переключение: `./manage.sh switch nail` (докачает при необходимости и перезапустит). Хотите сравнить с **основным** движком Strata (образ `xxdoman/strata-mi50`, другой prefill-стек) — готов A/B-стенд: [`INSTALL.md §10`](./INSTALL.md#10-ab-тест-основной-движок-strata-образ-xxdomanstrata-mi50) + `docker-compose.ab-xxdoman.yml`.

> ⚠️ Не используйте сборки с `REAP` в названии — из них физически удалены 51–192 из 256 экспертов
> (калибровка на английском), страдает русский язык и качество кода.

## Подключение агентов (шпаргалка)

```bash
# Claude Code CLI (нативный Anthropic-протокол, без прокси):
export ANTHROPIC_BASE_URL="http://<IP_хоста>:8085"
export ANTHROPIC_API_KEY="restrata-local"
claude
```

**Roo Code / Kilo Code / Cline**: Provider `OpenAI Compatible` · Base URL `http://<IP_хоста>:8085/v1` ·
API Key `none` · Model `ornith-1.5-35b-a3b-apex-mtp-i-quality` · Context `131072` · Temp `0.6`.
**OpenCode** и **Aider** — примеры конфигов в [INSTALL.md §7](./INSTALL.md#7-подключение-кодинг-агентов-roo-code-kilo-code-cline-claude-code-opencode-aider).

Для `Ornith` добавьте в Custom Instructions: *«Пиши по-русски; в `<think>` план сжато (2–4 пункта) и сразу к инструментам»*.

## Требования и подробности

- **Железо**: 1× MI50/MI60/Radeon VII (16 ГБ), ≥32 ГБ RAM, Linux с `amdgpu` (`/dev/kfd`, `/dev/dri`), Docker + Compose v2. ROCm на хосте **не нужен** — всё в образе.
- **Диск**: ~40 ГБ (модель + образ). Btrfs-хостам — про `chattr +C` и почему это важно: [INSTALL.md §1](./INSTALL.md#1-как-распределится-память-и-почему-важен-chattr-c-на-btrfs).
- **Полное руководство** (установка, Btrfs, агенты, обновление, troubleshooting на 14 пунктов): **[INSTALL.md](./INSTALL.md)**.

## Сборка из исходников

```bash
./build.sh                          # Docker multi-stage, GPU не требуется
```
CI (`.github/workflows/build.yml`) собирает образ, прогоняет smoke-тест бинаря и публикует `fastforsage/restrata-gfx906:latest` в Docker Hub.

## Структура репозитория

```text
install.sh                     # установка «под ключ» (проверки + Btrfs NOCOW + модель + контейнер + тест)
manage.sh                      # status/test/disk-check/btrfs-check/btrfs-fix/models/switch/логи
scripts/download-model.sh      # прямая докачиваемая загрузка GGUF без кэша в ~/.cache (SHA-256)
scripts/btrfs-helper.sh        # автонастройка/диагностика Btrfs (+C NODATACOW, compression=none)
docker-compose.run.yml         # готовый Compose под fastforsage/restrata-gfx906:latest
.env.example                   # профиль MI50 16 ГБ + 32 ГБ RAM (128K, q8_0, --lock-experts)
entrypoint.sh                  # entrypoint образа (токенизатор + конфиг + server.py)
Dockerfile · build.sh          # multi-stage сборка поверх mixa3607/rocm-gfx906:10.1-complete
gfx906-restrata.patch          # патч wave64/gfx906 (CMake, hip_compat, v_dot4_i32_i8)
strata-tiel.json               # пример ручного JSON-конфига strata-poly
INSTALL.md                     # подробное руководство по установке и агентам
.github/workflows/build.yml    # CI: сборка + smoke-тест + публикация в Docker Hub
```

## Благодарности

- [PolyStrata (SimplexAI Labs)](https://github.com/simplexai-labs/PolyStrata) — движок `strata-poly` с гибридной раскладкой экспертов VRAM+RAM и MTP;
- [mixa3607](https://github.com/mixa3607/ML-gfx906) — патченный ROCm 10.1 для `gfx906`;
- авторы моделей [mudler/Ornith-1.5](https://huggingface.co/mudler/Ornith-1.5-35B-A3B-APEX-MTP-GGUF), [peculiar-ragdoll](https://huggingface.co/peculiar-ragdoll) (Nail, Tiel), [Kwaipilot](https://huggingface.co/Kwaipilot/KAT-Coder-V2.5-Dev) / [gbuzhf](https://huggingface.co/gbuzhf) (KAT APEX-MTP GGUF).
