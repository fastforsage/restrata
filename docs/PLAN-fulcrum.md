# Fulcrum — план переписывания движка (Rust + ассемблер)

> **Fulcrum** («рычаг») — новый проект: собственный inference-движок для AMD `gfx906`
> (MI50/MI60/Radeon VII) на Rust с ассемблерными ядрами. От PolyStrata/strata-poly и
> прочих апстримов берём **только общие идеи** — ни строки чужого кода. Полный
> рефакторинг ради скорости.

## Принцип «пяти минут»

Зашли — вышли. Каждый шаг (PR) — один кирпич с зелёным CI и чётким критерием
приёмки; scope не расширяется по ходу. Никаких «пока посмотрю ещё».

## Целевые метрики (относительно текущего strata-poly стенда)

| Метрика | Сейчас (Ornith-35B, MI50) | Цель Fulcrum |
|---|---|---|
| decode | 59–62 ток/с | **≥ 90 ток/с** (×1.5) |
| prefill (128K) | базовый уровень §9.7 | **×2** (asm-ядра + zero-copy) |
| холодный старт до первого токена | 6–7 с | **< 3 с** |
| RAM-оверхед рантайма | Python-сервер + стек | **< 300 МБ** |
| чтение диска при генерации | 0 Б/с (mlock) | 0 Б/с (mmap + mlock, наш контроль) |

## Архитектура (newgen)

```text
fulcrum/                        # Rust-workspace (корень движка, отдельный от репо-обвязки)
├── Cargo.toml                  # workspace
├── crates/
│   ├── fulcrum-gguf            # E0: GGUF v3-ридер, zero-copy, dtype-таблица
│   ├── fulcrum-tokenizer       # E1: BPE/SentencePiece, vocab из GGUF, chat-template
│   ├── fulcrum-kernels         # E2/E4: GEMM/attention/MoE — сначала Rust, затем asm
│   │   ├── src/cpu/            #   x86-64: AVX2/AVX-512 microkernels (asm!, std::arch)
│   │   └── src/gpu/            #   gfx906: HIP FFI (dlopen libamdhip64) + GCN-коги
│   ├── fulcrum-runtime         # E3: KV-cache, MoE-роутер, раскладка экспертов, MTP-draft
│   └── fulcrum-server          # E3: HTTP: OpenAI /v1 + Anthropic /v1/messages (замена server.py)
└── fulcrum-cli                 # E0+: inspect / bench / generate
```

**Горячий путь — без Python.** Python остаётся только в репо-обвязке
(`manage.sh`, metrics-writer, веб) — она не входит в движок.

## Этапы

| # | Шаг | Содержание | Критерий приёмки |
|---|---|---|---|
| **E0** ✅ | Фундамент | workspace, `fulcrum-gguf` (ридер + синтетические тесты), CLI `inspect`, CI-job `cargo test` | CI зелёный; `fulcrum inspect` печатает метаданные реального GGUF |
| **E1** | Токенизатор | BPE/SPM из GGUF-метаданных, chat-template, детокенер | токенизация совпадает с эталонной (golden-тесты на 100 фразах) |
| **E2** | CPU-эталон | f32/f16 GEMM, softmax-attention, MoE-роутинг; forward «медленно, но правильно» | выходы ±1e-3 к эталону (замеры на риге) |
| **E3** | Рантайм | KV-cache (paged), mmap+mlock весов, batch-scheduler, HTTP-сервер OpenAI+Anthropic, замена `server.py` | `/v1/chat/completions` + `/health` отвечают; старт <3 с |
| **E4** | GPU | HIP через FFI (без крейтов-обёрток): kernels attention/GEMM/MoE; **ассемблер** — GCN5.1-коги (LLVM MC/RGA) для горячих ядер | decode ≥90 ток/с на Ornith-35B |
| **E5** | Скорость | asm-microkernels CPU (AVX), MTP/n-gram speculative decode, NVMe-вытеснение по нашему профилю | метрики из таблицы выше закрыты |
| **E6** | Интеграция | адаптер к репо restrata: образ, веб, manage.sh → Fulcrum; **ребрендинг** (README, образ `fulcrum-gfx906`) | стенд юзера работает на Fulcrum; старый путь — fallback |

## Стратегия ассемблера

1. **Сначала Rust** (`std::arch`, без unsafe-излишеств) — замерить, найти узкие места.
2. **Только горячее** — в asm уходят ядра по результатам профилирования
   (typical: GEMM-microkernel, attention-ядро, MoE-совмещение).
3. **CPU**: x86-64 asm через `asm!`/`std::arch::x86_64` (хост — Zen4: AVX2 + AVX-512).
4. **GPU**: gfx906 (GCN5.1) — коги на ассемблере ISA через LLVM MC или RGA,
   загрузка через HIP-FFI; валидация на риге после каждого ядра.

## Что берём из апстримов (идеи, не код)

- **Гибридная раскладка экспертов**: горячие — в HBM2, холодные — в RAM с `mlock` →
  своя эвристика hot/cold по профилю задачи (идея expert-profile).
- **MTP / speculative decoding**: собственная реализация draft- head (n-gram → MTP).
- **Квантованный KV** (q8_0) → свои схемы квантования KV и весов.
- **Принцип «0 Б/с с диска»** → mmap + mlock под нашим контролем.

## Риски и противоядия

| Риск | Противоядие |
|---|---|
| HIP-FFI + GCN-ассемблер — большой объём | этап E4 последний; до него CPU-эталон (E2) уже полезен; strata-poly остаётся fallback |
| Нет весов/рига в песочнице | golden-тесты на синтетике; верификация на риге по этапам |
| crates.io недоступен в песочнице | ядро (E0–E2) — std-only; крейты — только на этапе E3 с lockfile |
| Размывание scope («ещё фича») | правило пяти минут: один этап = один PR |

## Статус

- **E0 — в этом PR**: workspace `fulcrum/`, `fulcrum-gguf`-ридер с тестами,
  CLI `inspect`, CI-job `cargo test`.
- Дальше: E1 (токенизатор) — по тому же ритму, один кирпич за заход.
