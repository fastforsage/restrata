# Dockerfile — сборка restrata для AMD gfx906 (MI50 / MI60 / Radeon VII, wave64)
# поверх патченного ROCm 10.1 от mixa3607.
#
# restrata = "re-" (rebuilt / retrofitted / revived) + Strata: PolyStrata-движок,
# пересобранный под устаревшую Vega 20 (gfx906). Уважение к авторам Strata/PolyStrata
# сохранено — мы собираем их таргет `strata-poly`, а готовый бинарь в образе
# перекидываем в `restrata`.
#
# Исправления против исходной инструкции:
#   - -DSTRATA_HIP=ON  ->  -DSTRATA_HIP_GFX906=ON  (такого опциона STRATA_HIP нет)
#   - убраны ручные -DCMAKE_C/CXX_COMPILER и -DCMAKE_HIP_FLAGS (ломают enable_language(HIP))
#   - Docker Hub build: образ наследует HIP-тулчейн из базы, компиляция gfx906 идёт на CPU (GPU не нужен)
FROM mixa3607/rocm-gfx906:10.1-complete

ENV DEBIAN_FRONTEND=noninteractive
ENV ROCM_PATH=/opt/rocm
ENV PATH="${ROCM_PATH}/bin:${PATH}"

# GPU_MAX_HW_QUEUES=1 — стабильность на GCN.
# HSA_USERPTR_FOR_PAGED_MEM / HSA_SVM_FOR_PAGED_MEM = 0 — ОБЯЗАТЕЛЬНО на ROCm 10.1 (gfx906),
# иначе движок ведёт себя некорректно.
# HSA_OVERRIDE_GFX_VERSION не нужен на самой MI50 (она и так gfx906); оставлен закомментированным.
ENV GPU_MAX_HW_QUEUES=1
ENV HSA_USERPTR_FOR_PAGED_MEM=0
ENV HSA_SVM_FOR_PAGED_MEM=0
# ENV HSA_OVERRIDE_GFX_VERSION=9.0.6

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    cmake \
    ninja-build \
    git \
    patch \
    python3 \
    python3-pip \
    python3-venv \
    libcurl4-openssl-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
COPY . .

# Бонус-патч: native v_dot4_i32_i8 в image/DIT-пути на gfx906 (intrinsics.hpp).
# Не обязателен для сборки; игнорируется, если уже применён/неприменим.
RUN git apply gfx906-restrata.patch 2>/dev/null || patch -p1 < gfx906-restrata.patch 2>/dev/null || echo "gfx906 patch: skipped (already applied or n/a)"

# Сборка движка strata-poly (таргет PolyStrata) под архитектуру gfx906 (wave64).
# Тулчейн cmake/backends/hip.cmake сам ставит CMAKE_HIP_ARCHITECTURES=gfx906, STRATA_HIP_GFX906=1
# и находит hipcc/clang из /opt/rocm.
RUN cmake -S engine -B build-poly -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DSTRATA_HIP_GFX906=ON \
    -DCMAKE_HIP_ARCHITECTURES=gfx906 \
    && cmake --build build-poly --target strata-poly -j"$(nproc)"

# Перекидываем собранный бинарь PolyStrata в restrata (бренд проекта).
RUN mv /workspace/build-poly/strata-poly /usr/local/bin/restrata && chmod +x /usr/local/bin/restrata

# Бинарь: /usr/local/bin/restrata
# Для запуска на хосте без Docker: docker create --name t <img> && docker cp t:/usr/local/bin/restrata ./restrata && docker rm t
