# restrata-gfx906

**restrata** = «re-» (rebuilt / retrofitted / revived) + **Strata**: движок PolyStrata, пересобранный
под устаревшую AMD **gfx906** (Instinct **MI50 / MI60**, **Radeon VII**) — wave64, Vega 20. Поверх
патченного ROCm 10.1 от [mixa3607](https://github.com/mixa3607/ML-gfx906)
(`mixa3607/rocm-gfx906:10.1-complete`).

Мы с уважением относимся к авторам Strata/PolyStrata: собираем их таргет `strata-poly`, а готовый
бинарь в образе перекидываем в `restrata` — проект-обёртка для старого железа.

Образ собирается в CI (GitHub Actions) или локально через Docker и пушится в Docker Hub,
откуда его можно `docker pull`-нуть прямо на машину с MI50. **Для компиляции GPU не нужен** —
HIP-кодоген под gfx906 идёт на CPU (offload-arch).

> ⚠️ Исходная инструкция, на базе которой собран этот репозиторий, содержала ошибки, из-за которых
> сборка не поднималась. Исправления (см. `Dockerfile` и `gfx906-restrata.patch`):
> - автоматическое клонирование закреплённого коммита `simplexai-labs/PolyStrata` внутри multi-stage `Dockerfile` (если `./engine` отсутствует в контексте);
> - флаг сборки `-DSTRATA_HIP=ON` → **`-DSTRATA_HIP_GFX906=ON -DSTRATA_ENABLE_HIP=OFF -DSTRATA_PORTABLE=ON`** с явным ROCm LLVM clang/clang++ из `/opt/rocm/llvm/bin`;
> - разблокировка таргета `strata-poly` для `STRATA_HIP_GFX906` (wave64) и недостающих HIP/hipBLAS/VMM совместимых обёрток в `gfx906-restrata.patch`;
> - запуск на ROCm 10.1 требует `HSA_USERPTR_FOR_PAGED_MEM=0` и `HSA_SVM_FOR_PAGED_MEM=0`;
> - веса для 16 ГБ HBM2 — **UD-IQ3_XXS (13.2 ГБ)**, а не «UD-Q3_K_XL/Q4_K_M 14–16 ГБ» (таких нет);
> - реалистичная скорость на одной MI50 (Tiel UD-IQ3_XXS) — **~33–46 ток/с**, а не 55–68.

---

## Структура

```
Dockerfile                     # multi-stage сборка поверх mixa3607/rocm-gfx906:10.1-complete; бинарь -> /usr/local/bin/restrata
gfx906-restrata.patch          # патч совместимости strata-poly с wave64 gfx906 (CMake, hip_compat shims, v_dot4_i32_i8)
strata-tiel.json               # исправленный конфиг (backend hip + env-свитчи gfx906)
build.sh                       # локальная сборка через Docker
docker-compose.run.yml         # запуск собранного образа на хосте с MI50
.github/workflows/build.yml    # CI: собрать, проверить бинарь и запушить в Docker Hub
```

---

## Путь A. GitHub Actions → Docker Hub (рекомендуемый)

1. Создай пустой репозиторий на GitHub и запушь в него содержимое этой папки:
   ```bash
   git init -b main
   git add -A
   git commit -m "restrata gfx906 build"
   git remote add origin git@github.com:<юзер>/<репо>.git
   git push -u origin main
   ```
2. В репо: **Settings → Secrets and variables → Actions → New repository secret**:
   - `DOCKERHUB_USERNAME` — твой логин на Docker Hub
   - `DOCKERHUB_TOKEN` — access token (https://hub.docker.com/settings/security)
3. **Actions → workflow "build restrata gfx906" → Run workflow** (или просто push в main).
4. Через ~20–60 мин (сборка HIP тяжёлая) образ появится в Docker Hub:
   `<твой_юзер>/restrata-gfx906:latest`.

> Ресурсы: GitHub-hosted `ubuntu-latest` (4 ядра / 7 GiB) может не хватить по памяти/времени.
> Если сборка падает с OOM — подними лимиты в `build.yml` или смени `runs-on` на self-hosted
> runner с большей RAM (GPU при сборке не нужен).

## Путь B. Локально (если есть Docker + достаточно RAM/ядер)

```bash
./build.sh                       # соберёт restrata-gfx906:local
# извлечь бинарь без запуска контейнера:
docker create --name t restrata-gfx906:local
docker cp t:/usr/local/bin/restrata ./restrata
docker rm t
```

---

## Запуск на MI50

```bash
# в docker-compose.run.yml замени <твой_юзер> на свой Docker Hub логин
docker compose -f docker-compose.run.yml up -d
```

Обязательные env при запуске (уже в compose):
`HSA_USERPTR_FOR_PAGED_MEM=0`, `HSA_SVM_FOR_PAGED_MEM=0`, `GPU_MAX_HW_QUEUES=1`.
`HSA_OVERRIDE_GFX_VERSION=9.0.6` нужен только если карта не gfx906.

Конфиг движка — `strata-tiel.json` (положи его туда, куда смотрит твой запуск,
обычно `terminal/strata-tiel.json` внутри контейнера). Он уже содержит блок `env` с
gfx906-свитчами; `STRATA_OLD_Q80_SCALED=1` обязателен при `--kv q8_0`.

---

## Веса (Tiel Coder 35B-A3B)

Репозиторий: `peculiar-ragdoll/Tiel-Coder-35B-A3B-GGUF`.
Для 16 ГБ HBM2 MI50 — **UD-IQ3_XXS (13.2 ГБ)** (влезает целиком, не ходит по PCIe).
```bash
hf download peculiar-ragdoll/Tiel-Coder-35B-A3B-GGUF \
  Tiel-Coder-35B-A3B-UD-IQ3_XXS.gguf --local-dir Tiel
```

---

## Ожидаемая производительность (одна MI50 16 ГБ, Tiel UD-IQ3_XXS)

Декод **~33–46 ток/с**, префилл — сотни ток/с. Число 55–68 ток/с из исходной
инструкции относится к Ornith Q4_K_M на q36-пути, не к Tiel в 16 ГБ.

---

## Патч (`gfx906-restrata.patch`)

Обязательный патч поверх закреплённого коммита `simplexai-labs/PolyStrata`:
- включает сборку таргета `strata-poly` при `-DSTRATA_HIP_GFX906=ON` (компиляция `src/poly/*.cu` как HIP без NVIDIA PTX/CUDA driver);
- дополняет `engine/include/strata/platform/hip_compat/` обёртками `cuda.h` (HIP VMM), `cublas_v2.h`, `strata_hip.h` (wave64-безопасные 32-lane `__all_sync`/`__any_sync`/`__ballot_sync`, атрибуты устройств, 2D-копии, графы);
- переводит `src/poly/*` и `peer_experts.cpp` на AMD/HIP-пути при `STRATA_HIP_GFX906` (без RDNA wave32-специфичных ядер);
- добавляет нативный `v_dot4_i32_i8` (`__builtin_amdgcn_sdot4`) для `__gfx906__` в `strata::hip_compat::dp4a()`.

Строго проверяется и применяется автоматически в `Dockerfile` (`git apply --check` + `git apply`).
