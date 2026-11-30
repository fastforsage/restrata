# restrata-gfx906

**restrata** = «re-» (rebuilt / retrofitted / revived) + **Strata**: движок PolyStrata (`strata-poly`),
пересобранный под AMD **gfx906** (Instinct **MI50 / MI60**, **Radeon VII** — wave64, Vega 20) поверх
патченного ROCm 10.1 от [mixa3607](https://github.com/mixa3607/ML-gfx906)
(`mixa3607/rocm-gfx906:10.1-complete`).

Готовый образ опубликован в Docker Hub:
**[`fastforsage/restrata-gfx906:latest`](https://hub.docker.com/r/fastforsage/restrata-gfx906)**

---

## Быстрый запуск готового образа на хосте с MI50 (Docker Compose)

Для запуска достаточно одного файла [`docker-compose.run.yml`](./docker-compose.run.yml) и `.gguf`-модели.

### 1. Подготовьте папки и скачайте `.gguf`

Для одной карты **MI50 16 ГБ** оптимален квант **Tiel Coder 35B-A3B UD-IQ3_XXS** (~13.6 ГБ со встроенным MTP-блоком спекулятивного декодирования):

```bash
mkdir -p ~/strata/gguf ~/strata/data ~/strata/configs

# Вариант с MTP draft-блоком (рекомендуемый апстримом PolyStrata):
hf download peculiar-ragdoll/Tiel-Coder-35B-A3B-GGUF-MTP \
  Tiel-Coder-35B-A3B-MTP-UD-IQ3_XXS.gguf \
  --local-dir ~/strata/gguf
```

*(Подойдёт и любой другой поддерживаемый `strata-poly` `.gguf` в `~/strata/gguf` — Qwen3.6, Ornith, Gemma 4, MiniCPM-V, LFM 2.5 и т.д.: при первом старте контейнер сам найдёт `.gguf`, извлечёт его токенизатор в `~/strata/data/packs/...` и поднимет HTTP/Web-сервер.)*

### 2. Запустите контейнер

```bash
docker compose -f docker-compose.run.yml pull
docker compose -f docker-compose.run.yml up -d
docker logs -f restrata
```

После загрузки весов сервис доступен на порту `8085`:
- **Web UI (чат)**: `http://<IP_хоста>:8085/`
- **Монитор запросов**: `http://<IP_хоста>:8085/api-monitor`
- **OpenAI API**: `http://<IP_хоста>:8085/v1/chat/completions` (`GET /v1/models`)
- **Anthropic API**: `http://<IP_хоста>:8085/v1/messages`
- **Healthcheck**: `curl http://127.0.0.1:8085/health`

### 3. Полезные переменные окружения (задаются через `.env` или `environment`)

| Переменная | По умолчанию | Описание |
|---|---|---|
| `MODELS_DIR` | `~/strata/gguf` | Папка с `.gguf` на хосте (монтируется в `/models`) |
| `DATA_DIR` | `~/strata/data` | Кэш токенизатора, `expert-profile.txt` и логи (`/data`) |
| `CONFIGS_DIR` | `~/strata/configs` | Папка автогенерируемого/ручного JSON-конфига (`/work`) |
| `STRATA_PORT` | `8085` | HTTP-порт Web UI и OpenAI/Anthropic API |
| `STRATA_MODEL` | *(автопоиск в `/models`)* | Явный путь к модели, например `/models/Tiel-Coder-35B-A3B-MTP-UD-IQ3_XXS.gguf` |
| `STRATA_CONTEXT` | `65536` | Контекст в токенах (`32768`, `65536`, `131072`) |
| `STRATA_KV` | `auto` | `auto` ставит `q8_0` для Qwen3.6/Tiel/Ornith/MiniCPM-V/LFM2 и `fp16` для остальных |
| `STRATA_VRAM_RESERVE_MIB` | `1024` | Свободный запас VRAM на карте (МиБ) |
| `STRATA_GPUS` | *(пусто — 1 карта)* | Несколько MI50 через запятую (например `0,1`) — включает `--layer-split auto` |
| `STRATA_PARALLEL` | `1` | Параллельные слоты запросов (`--parallel`) |
| `STRATA_API_TOKEN` | *(пусто — без ключа)* | Bearer / `x-api-key` для защиты `/v1/*` |
| `STRATA_EXTRA_ARGS` | *(пусто)* | Доп. флаги `strata-poly` (например `--lock-experts --threads 16 --no-draft`) |
| `STRATA_CONFIG` | *(пусто — авто)* | Путь к ручному конфигу (например `/work/strata-tiel.json`) |

---

## Структура репозитория

```text
Dockerfile                     # multi-stage сборка поверх mixa3607/rocm-gfx906:10.1-complete
entrypoint.sh                  # entrypoint по умолчанию (автоизвлечение токенизатора + запуск server.py)
docker-compose.run.yml         # готовый Docker Compose для fastforsage/restrata-gfx906:latest
strata-tiel.json               # пример ручного конфига strata-poly для Tiel Coder на MI50
gfx906-restrata.patch          # патч совместимости strata-poly с wave64 gfx906 (CMake, hip_compat, v_dot4_i32_i8)
build.sh                       # локальная сборка образа через Docker
.github/workflows/build.yml    # CI: сборка, smoke-тест бинаря и публикация в Docker Hub
```

---

## Локальная сборка (опционально, GPU не требуется)

```bash
./build.sh                       # соберёт restrata-gfx906:local
```

---

## Технические детали патча (`gfx906-restrata.patch`)

Патч поверх закреплённого коммита `simplexai-labs/PolyStrata`:
- включает сборку таргета `strata-poly` при `-DSTRATA_HIP_GFX906=ON -DSTRATA_ENABLE_HIP=OFF -DSTRATA_PORTABLE=ON` с ROCm LLVM `clang`/`clang++`;
- дополняет `engine/include/strata/platform/hip_compat/` обёртками `cuda.h` (HIP VMM), `cublas_v2.h`, `strata_hip.h` (wave64-безопасные 32-lane `__all_sync`/`__any_sync`/`__ballot_sync`, атрибуты устройств, 2D-копии, графы);
- переводит `src/poly/*` и `peer_experts.cpp` на AMD/HIP-пути при `STRATA_HIP_GFX906` (без RDNA wave32-специфичных ядер);
- добавляет нативный `v_dot4_i32_i8` (`__builtin_amdgcn_sdot4`) для `__gfx906__` в `strata::hip_compat::dp4a()`.
