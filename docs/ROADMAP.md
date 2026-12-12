# Roadmap — новые модели: Qwen3.5 Flash и Qwen4

> Цель: **Qwen3.5 Flash** (self-host эквивалент) и **Qwen4-35B-A3B** на стенде
> restrata (MI50 32 ГБ, strata-poly, gfx906). Дата аудита: 09.12.2026.

## Аудит

### Qwen3.5 Flash

| Факт | Значение для нас |
|---|---|
| **Flash = hosted API** (Alibaba Cloud), open-weight нет | Self-host = **`Qwen3.5-35B-A3B`** (Apache 2.0) — это и есть цель |
| Архитектура |40 слоёв: **3×Gated DeltaNet + 1×Gated Attention** (гибрид3:1), MoE 256 экспертов (8 routed + 1 shared), hidden 2048, ~3B active |
| MTP | обучен (multi-steps) → speculative decoding |
| Контекст | 262 144 нативно (расширяем до 1M), thinking по умолчанию |
| Размер квантов | Q4 ≈ 22 ГБ (Ollama) — **влезает в 32 ГБ** |
| **Совместимость с движком** | ✅ **высокая**: архитектура = семейство `qwen35moe`, который **уже поддержан** (наш патч `gfx906-restrata.patch` правит `engine/src/poly/qwen35.cpp`; на стенде работает Qwen3.6-35B — тот же GDN-гибрид, те же 10 полных attention из 40) |
| GGUF | bartowski / unsloth / официальные кванты |

**Вывод:** ближайшая и самая дешёвая цель — drop-in с проверкой.

### Qwen4-35B-A3B

| Факт | Значение для нас |
|---|---|
| Релиз | **3 декабря 2026**, Apache 2.0, text+image+video |
| Архитектура | **новое поколение**: Qwen Sparse Attention (QSA, indexer512 групп), **4 residual streams + gated mixing**, **PLE — per-layer n-gram embedding (20.5B параметров!)**, MTP-сайдкар, MoE 256 (8+1), ~35B/3.8B active |
| **Требование движка** | ⚠️ **llama.cpp ≥ b12969** (`--ple`, QSA, `--spec-type draft-mtp`) — **наш b12717 старый → нужен апгрейд** |
| Память | Q4_K_M: bartowski **37.3 GB** (PLE внутри) / Xylolabs **35.17 GB** / unsloth UD-Q4_K_M 35.18 GB (trunk 23.7 + lookup 11.5). **Целиком в 32 ГБ не влезает** → обязателен сплит PLE |
| Сплит для нас | ✅ готовое решение: **`-ot per_layer_token_embd=CPU`** (официальный пресет VRAM+RAM) — PLE ≈ 11–12 ГБ в `mlock`-RAM, trunk+эксперты в VRAM — **в духе нашей схемы «0 Б/с с диска»** |
| MTP | sidecar `mtp-Qwen4-35B-A3B-Q8_0.gguf` (1.3 GB), `--spec-type draft-mtp -md … --spec-draft-n-max 3`; по замерам Qwen **+22%** decode |
| GGUF | ✅ day-0: официальные Q4_K_M/Q6_K/Q8_0, bartowski, unsloth, Xylolabs |

**Вывод:** две работы — (1) пересборка движка на ≥b12969 с переносом gfx906-патчей,
(2) стратегия PLE-памяти. Дальше — пресет и замеры.

### Стенд (что у нас есть)

- MI50 **32 ГБ** HBM2, `mlock`-схема: эксперты HBM2 + холодные в RAM, 0 Б/с с диска
- strata-poly (форк Niko1221/Strata, б b12717) + свои патчи gfx906: FP16 prompt-путь, rocBLAS-таблицы, qwen35moe, value-split, эксперты-staging
- Рабочие модели: Ornith-35B, Qwen3.6-35B (nail), KAT, Tiel, Qwopus-семейство
- База замеров: decode 59–62 ток/с (Ornith Q4), prefill/eff — см. README

---

## Статус этапов

| Этап | Статус | Что сделано |
|---|---|---|
| R1 Qwen3.5 | ✅ код готов, замеры — заюзером | пресет `qwen35` (`bartowski/Qwen_Qwen3.5-35B-A3B-GGUF`, Q4_K_M 22.3 ГБ) + `strata-qwen35.json` (ctx 131072, KV q8_0) |
| R2 движок | ✅ перенесён | `POLYSTRATA_COMMIT` → `88dcc0a` (апстрим с `qwen4.hpp`), `gfx906-restrata.patch` перенесён на новую ревизию (15 файлов, +156/−64, dry-run 100%) |
| R3 Qwen4 | ✅ код готов, замеры — заюзером | пресет `qwen4` (`bartowski/Qwen4-35B-A3B-GGUF`, Q4_K_M 37.3 ГБ, один файл) + `strata-qwen4.json`; **упрощение против плана**: PLE апстрим маппит в host-RAM штатно (без `-ot`), embedded MTP `blk.40` включён по умолчанию (sidecar не нужен), KV q8_0 по умолчанию для `qwen4exp` в entrypoint |
| R4 доки | ✅ | этот статус; «Проверенные модели» НЕ трогаем до замеров |
| R5 оптимизации | ⏳ по факту замеров | MTP уже включён по умолчанию (обе модели), YaRN/value-split — после замеров |

---

## План работ

### R1 — Qwen3.5-35B-A3B (эквивалент Flash) 🔜 ближайший
1. Найти и скачать GGUF (bartowski Q4_K_M / UD-вариант) — `download-model.sh` (пресет)
2. Проверка на текущем b12717: загрузка, чат, `strata-*.json`-пресет (`qwen35moe`-класс — ожидаемо работает)
3. Smoke: длина контекста, thinking-режим, токенизатор
4. Замеры во вкладке Benchmark: decode/prefill/eff против Ornith и nail → решение о «Проверенных моделях»
5. Документация: пресет в `restrata-models.js`, INSTALL-строка

### R2 — апгрейд движка до ≥ b12969 (блокер Qwen4)
> **Уточнено при выполнении:** апстрим — **PolyStrata** (не llama.cpp): коммит `88dcc0a` уже содержит
> `qwen4.hpp`/`qwen4.metal` и RFC по Qwen4 → блокер снимается обновлением `POLYSTRATA_COMMIT`.
1. Апстрим Strata / llama.cpp master (дек2026) — что изменилось с b12717
2. Перенести наши gfx906-патчи: FP16 prompt, rocBLAS, qwen35moe, value-split, staging
3. **Регрессия**: Ornith + nail + Tiel — замеры не хуже базы (дельта <5%)
4. Сборка образа, CI, замена тега

### R3 — Qwen4-35B-A3B
> **Уточнено при выполнении:** PolyStrata читает **2-шардный unsloth** напрямую (mmap, без репака);
> PLE маппится в host-RAM **штатно**; embedded MTP (`blk.40`) включён по умолчанию (CUDA/HIP/Metal),
> sidecar и `-ot per_layer_token_embd=CPU` (флаги llama.cpp) НЕ требуются. Пресет — bartowski Q4_K_M
> (один файл,37.3 GB): ядро в VRAM, PLE/эксперты — через штатный host-mapping и expert-cache.
1. Квант: **Xylolabs Q4_K_M (35.17 GB)** — публикует VRAM+RAM-пресеты, либо unsloth UD-Q4_K_M (2 шарда)
2. Память: `-ot per_layer_token_embd=CPU` (PLE в mlock-RAM), эксперты в VRAM, KV q8_0 — сверка с лимитом 32 ГБ
3. MTP: sidecar Q8_0 + `--spec-type draft-mtp` → сравнение decode с/без
4. Замеры: decode/prefill/eff, стабильность длинного контекста (262K), сравнение с Qwen3.5/Ornith
5. Риски: новые ядра QSA/gated-residual на gfx906 — производительность неизвестна; при провале — остаёмся на Qwen3.5

### R4 — интеграция и документация
1. Пресеты: `download-model.sh`, `restrata-models.js`, i18n-строки
2. После замеров — «Проверенные модели» (не раньше!), README/INSTALL
3. Хронология в `docs/HISTORY.md`

### R5 — оптимизации (по факту замеров)
- MTP-speculative как основной путь decode (обе модели)
- value-split / HIP-ядро под геометрию Qwen4 (если совместима)
- YaRN-конфиг для длинного контекста (262K+)

---

## Риски

| Риск | Противоядие |
|---|---|
| Перенос b12717 → b12969 ломает патчи | R2 с обязательной регрессией до начала R3 |
| PLE Qwen4 не влезает / сплит медленный | официальный `-ot per_layer_token_embd=CPU`; запас RAM (mlock) проверить заранее |
| QSA-ядра медленны на gfx906 | замеры на R3; fallback — Qwen3.5 |
| Flash = только API | open-weight эквивалент 35B-A3B полностью закрывает локальную цель |

## Критерии успеха

1. **Qwen3.5-35B-A3B**: работает на текущем движке, decode ≥ 55 ток/с, eff не хуже Ornith −10%
2. **Qwen4-35B-A3B**: работает на ≥b12969 со сплитом PLE, decode ≥ 45 ток/с, MTP даёт прирост
3. Обе модели — пресеты + замеры + документация, стенд стабилен (регрессий нет)
