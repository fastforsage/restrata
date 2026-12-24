# Dockerfile — сборка restrata для AMD gfx906 (MI50 / MI60 / Radeon VII, wave64)
# поверх патченного ROCm 10.1 от mixa3607 (mixa3607/rocm-gfx906:10.1-complete).
#
# restrata = "re-" (rebuilt / retrofitted / revived) + Strata: движок PolyStrata
# (таргет `strata-poly`), пересобранный под Vega 20 (gfx906, wave64) и установленный
# в финальном образе как `/usr/local/bin/restrata` (плюс симлинк `strata-poly`).
# Для сборки GPU не нужен — HIP offload-кодоген под gfx906 выполняется на CPU.

ARG BASE_IMAGE=mixa3607/rocm-gfx906:10.1-complete

# ---------------------------------------------------------------------------
# Stage 1: builder — клонирование PolyStrata, патч gfx906 и компиляция strata-poly
# ---------------------------------------------------------------------------
FROM ${BASE_IMAGE} AS builder

ENV DEBIAN_FRONTEND=noninteractive \
    ROCM_PATH=/opt/rocm \
    HIP_PATH=/opt/rocm \
    HIP_PLATFORM=amd \
    PATH="/opt/rocm/bin:/opt/rocm/llvm/bin:${PATH}"

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    cmake \
    git \
    libatomic1 \
    libcurl4-openssl-dev \
    libgomp1 \
    ninja-build \
    patch \
    pkg-config \
    python3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
COPY . /workspace/

ARG POLYSTRATA_REPO=https://github.com/simplexai-labs/PolyStrata.git
ARG POLYSTRATA_COMMIT=88dcc0ab182b7d8c4f74eea74d8712d57bbb4d9d
ARG BUILD_JOBS=

# Если контекст сборки содержит только обёртку restrata (как в GitHub Actions),
# подтягиваем закреплённый коммит upstream PolyStrata; затем строго применяем патч gfx906.
RUN set -eux; \
    if [ ! -d /workspace/engine ]; then \
      git init /tmp/polystrata-src; \
      git -C /tmp/polystrata-src remote add origin "${POLYSTRATA_REPO}"; \
      git -C /tmp/polystrata-src fetch --depth 1 origin "${POLYSTRATA_COMMIT}"; \
      git -C /tmp/polystrata-src checkout --detach FETCH_HEAD; \
      rm -rf /tmp/polystrata-src/.git; \
      cp -a --update=none /tmp/polystrata-src/. /workspace/ 2>/dev/null || cp -a /tmp/polystrata-src/. /workspace/; \
      rm -rf /tmp/polystrata-src; \
    fi; \
    if ! git apply --reverse --check /workspace/gfx906-restrata.patch >/dev/null 2>&1; then \
      git apply --check /workspace/gfx906-restrata.patch; \
      git apply /workspace/gfx906-restrata.patch; \
    fi; \
    if ! git apply --reverse --check /workspace/poly-tuning.patch >/dev/null 2>&1; then \
      git apply --check /workspace/poly-tuning.patch; \
      git apply /workspace/poly-tuning.patch; \
    fi; \
    if ! git apply --reverse --check /workspace/poly-rocblas-gemm.patch >/dev/null 2>&1; then \
      git apply --check /workspace/poly-rocblas-gemm.patch; \
      git apply /workspace/poly-rocblas-gemm.patch; \
    fi; \
    if ! git apply --reverse --check /workspace/poly-hipfix.patch >/dev/null 2>&1; then \
      git apply --check /workspace/poly-hipfix.patch; \
      git apply /workspace/poly-hipfix.patch; \
    fi; \
    git apply --check /workspace/poly-granite-tokenizer.patch; \
    git apply /workspace/poly-granite-tokenizer.patch; \
    git apply --check /workspace/poly-nemotron-tokenizer.patch; \
    git apply /workspace/poly-nemotron-tokenizer.patch; \
    git apply --check /workspace/poly-nemotron-chat.patch; \
    git apply /workspace/poly-nemotron-chat.patch; \
    git apply --check /workspace/poly-nemotron-stop.patch; \
    git apply /workspace/poly-nemotron-stop.patch; \
    git apply --check /workspace/poly-nemotron-registry.patch; \
    git apply /workspace/poly-nemotron-registry.patch; \
    cp /workspace/poly-granite/granite* /workspace/engine/src/poly/; \
    cp /workspace/poly-nemotron/nemotron.cpp /workspace/poly-nemotron/nemotron.hpp /workspace/poly-nemotron/nemotron_gpu.cu /workspace/poly-nemotron/nemotron_gpu.hpp /workspace/engine/src/poly/; \
    mkdir -p /workspace/engine/src/poly/nemotron_ref; \
    cp /workspace/poly-nemotron/layout.hpp /workspace/poly-nemotron/weights.hpp /workspace/poly-nemotron/quant_moe.hpp /workspace/poly-nemotron/stream_moe.hpp /workspace/poly-nemotron/ranges.hpp /workspace/poly-nemotron/failure_latch.hpp /workspace/engine/src/poly/nemotron_ref/; \
    git apply --check /workspace/poly-granite.patch; \
    git apply /workspace/poly-granite.patch

# Сборка strata-poly под gfx906 (wave64 compat layer: STRATA_HIP_GFX906=ON, STRATA_ENABLE_HIP=OFF).
# STRATA_PORTABLE=ON исключает -march=native хоста сборки, чтобы бинарь работал на любом x86-64 AVX2 CPU.
RUN set -eux; \
    BITCODE_FLAG=""; \
    for bc in "${ROCM_PATH}/lib/llvm/amdgcn/bitcode" "${ROCM_PATH}/amdgcn/bitcode"; do \
      if [ -d "${bc}" ]; then \
        BITCODE_FLAG="--rocm-path=${ROCM_PATH} --rocm-device-lib-path=${bc}"; \
        break; \
      fi; \
    done; \
    JOBS="${BUILD_JOBS:-$(nproc)}"; \
    cmake -S /workspace/engine -B /workspace/build-poly -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_C_COMPILER="${ROCM_PATH}/llvm/bin/clang" \
      -DCMAKE_CXX_COMPILER="${ROCM_PATH}/llvm/bin/clang++" \
      -DCMAKE_HIP_COMPILER="${ROCM_PATH}/llvm/bin/clang++" \
      -DCMAKE_HIP_COMPILER_ROCM_ROOT="${ROCM_PATH}" \
      -DCMAKE_PREFIX_PATH="${ROCM_PATH}" \
      -DCMAKE_HIP_ARCHITECTURES="gfx906" \
      -DCMAKE_C_FLAGS="-w" \
      -DCMAKE_CXX_FLAGS="-w" \
      -DCMAKE_HIP_FLAGS="${BITCODE_FLAG} -mllvm -amdgpu-sched-strategy=max-ilp -w" \
      -DSTRATA_PORTABLE=ON \
      -DSTRATA_HIP_GFX906=ON \
      -DSTRATA_ENABLE_HIP=OFF \
      -DSTRATA_BUILD_INKLING=OFF \
      -DSTRATA_BUILD_HY4=OFF \
      -DSTRATA_BUILD_TESTS=OFF; \
    cmake --build /workspace/build-poly --target strata-poly tune_rocblas_poly --parallel "${JOBS}" -- -k 0; \
    test -x /workspace/build-poly/strata-poly; \
    test -x /workspace/build-poly/tune_rocblas_poly; \
    /opt/rocm/bin/hipcc -O2 -std=c++17 --offload-arch=gfx906 \
      /workspace/dev/test-mamba2-hip.cpp -o /workspace/build-poly/restrata-mamba2-hip-test; \
    test -x /workspace/build-poly/restrata-mamba2-hip-test; \
    /opt/rocm/bin/hipcc -O2 -std=c++17 --offload-arch=gfx906 -I/workspace/engine/include \
      /workspace/dev/test-nemotron-moe-hip.cpp -o /workspace/build-poly/restrata-nemotron-moe-hip-test; \
    test -x /workspace/build-poly/restrata-nemotron-moe-hip-test

# The optional picture reader is a separate encoder used by the same server.
# Build both its portable CPU implementation and the gfx906 HIP implementation.
RUN set -eux; \
    JOBS="${BUILD_JOBS:-$(nproc)}"; \
    cmake -S /workspace/terminal/tools/vision -B /workspace/build-vision-cpu -G Ninja \
      -DCMAKE_BUILD_TYPE=Release -DSTRATA_PORTABLE=ON; \
    cmake --build /workspace/build-vision-cpu --target strata-vision --parallel "${JOBS}"; \
    cmake -S /workspace/terminal/tools/vision -B /workspace/build-vision-hip -G Ninja \
      -DCMAKE_BUILD_TYPE=Release -DSTRATA_PORTABLE=ON -DSTRATA_VISION_HIP=ON \
      -DSTRATA_VISION_HIP_ARCHS=gfx906 -DCMAKE_C_COMPILER=/opt/rocm/llvm/bin/clang \
      -DCMAKE_CXX_COMPILER=/opt/rocm/llvm/bin/clang++ -DCMAKE_HIP_COMPILER=/opt/rocm/llvm/bin/clang++ \
      -DCMAKE_HIP_COMPILER_ROCM_ROOT=/opt/rocm -DCMAKE_PREFIX_PATH=/opt/rocm; \
    cmake --build /workspace/build-vision-hip --target strata-vision --parallel "${JOBS}"; \
    /workspace/build-vision-cpu/bin/strata-vision --version; \
    test -x /workspace/build-vision-hip/bin/strata-vision-hip

# Embed the Restrata web UI in the image; no host web-native mount is required.
RUN set -eux; \
    python3 /workspace/scripts/patch-native-web.py /workspace/terminal/serve/web; \
    test -f /workspace/terminal/serve/web/model-diagnostics.js; \
    grep -q 'bench-intelligence' /workspace/terminal/serve/web/index.html; \
    grep -q 'dl-card' /workspace/terminal/serve/web/index.html

# Подготавливаем runtime-дерево terminal/ без исходников C++ и объектных файлов сборки.
RUN set -eux; \
    mkdir -p /stage/workspace/engine/third_party; \
    if [ -d /workspace/terminal ]; then \
      cp -a /workspace/terminal /stage/workspace/terminal; \
    fi; \
    for f in polystrata.py setup.sh strata-tiel.json; do \
      if [ -f "/workspace/${f}" ]; then \
        cp -a "/workspace/${f}" "/stage/workspace/${f}"; \
      fi; \
    done; \
    if [ -d /workspace/terminal ] && [ -f /workspace/strata-tiel.json ]; then \
      cp -a /workspace/strata-tiel.json /stage/workspace/terminal/strata-tiel.json; \
    fi; \
    if [ -d /workspace/engine/third_party/strata-gguf-py ]; then \
      cp -a /workspace/engine/third_party/strata-gguf-py /stage/workspace/engine/third_party/strata-gguf-py; \
    fi

# ---------------------------------------------------------------------------
# Stage 2: runtime — чистый образ без гигабайтов build-артефактов
# ---------------------------------------------------------------------------
FROM ${BASE_IMAGE}

ENV DEBIAN_FRONTEND=noninteractive \
    ROCM_PATH=/opt/rocm \
    PATH="/opt/rocm/bin:${PATH}" \
    LD_LIBRARY_PATH="/opt/rocm/lib" \
    GPU_MAX_HW_QUEUES=1 \
    HSA_USERPTR_FOR_PAGED_MEM=0 \
    HSA_SVM_FOR_PAGED_MEM=0 \
    PYTHONUNBUFFERED=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    libatomic1 \
    libdrm-amdgpu1 \
    libdrm2 \
    libelf1t64 \
    libgomp1 \
    libnuma1 \
    libpci3 \
    libtinfo6 \
    python3 \
    python3-pip \
    python3-venv \
    tini \
    tzdata \
    zlib1g \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace

COPY --from=builder /stage/workspace/ /workspace/
COPY --from=builder /workspace/build-poly/strata-poly /usr/local/bin/restrata
COPY --from=builder /workspace/build-poly/tune_rocblas_poly /usr/local/bin/tune_rocblas_poly
COPY --from=builder /workspace/build-poly/restrata-mamba2-hip-test /usr/local/bin/restrata-mamba2-hip-test
COPY --from=builder /workspace/build-poly/restrata-nemotron-moe-hip-test /usr/local/bin/restrata-nemotron-moe-hip-test
COPY --from=builder /workspace/build-vision-cpu/bin/strata-vision /usr/local/bin/strata-vision
COPY --from=builder /workspace/build-vision-hip/bin/strata-vision-hip /usr/local/bin/strata-vision-hip
COPY entrypoint.sh /usr/local/bin/restrata-entrypoint
# Живые данные панели родного веба (встраивается manage.sh web-patch):
COPY scripts/metrics-writer.py /workspace/metrics-writer.py
COPY scripts/downloader.py scripts/diagnostic_jobs.py scripts/patch-server-downloads.py /workspace/
# Read-only synthetic GGUF fixture generator for the explicit web GPU diagnostic.
COPY dev/nemotron-fixture-run.py dev/test-nemotron-layout-cli.py dev/test-nemotron-layout.py /workspace/restrata-tests/dev/
COPY engine-reference/nemotron_layout.py /workspace/restrata-tests/engine-reference/
RUN chmod 0755 /workspace/restrata-tests/dev/nemotron-fixture-run.py
# Header-only architecture inspection; this does not enable Granite inference.
COPY engine-reference/granite_layout.py /workspace/granite-layout.py
# Наблюдатель старта: печатает в docker logs итоговое время до готовности /health
# (бутстрап уходит в os.execv и напечатать сам уже не может):
COPY scripts/startup-watcher.py /workspace/startup-watcher.py

RUN set -eux; \
    chmod 0755 /usr/local/bin/restrata /usr/local/bin/restrata-entrypoint; \
    ln -sf /usr/local/bin/restrata /usr/local/bin/strata-poly; \
    if [ -d /workspace/terminal ]; then \
      mkdir -p /workspace/terminal/engine; \
      ln -sf /usr/local/bin/restrata /workspace/terminal/engine/strata-poly; \
      if [ -f /workspace/terminal/requirements.txt ]; then \
        python3 -m venv /workspace/.venv; \
        /workspace/.venv/bin/pip install --no-cache-dir -r /workspace/terminal/requirements.txt; \
      fi; \
    fi

# Smoke-проверка во время сборки (без GPU): все shared-библиотеки разрешаются,
# а бинарь стартует и печатает usage без падения.
RUN set -eux; \
    LD_LIBRARY_PATH="/opt/rocm/lib" ldd /usr/local/bin/restrata; \
    miss="$(LD_LIBRARY_PATH=/opt/rocm/lib ldd /usr/local/bin/restrata | grep 'not found' | grep -v -E 'libcuda\.so|libnvidia|libhsa-runtime64|libdrm_amdgpu' || true)"; \
    if [ -n "${miss}" ]; then \
      echo "Unresolved shared libraries for /usr/local/bin/restrata:" >&2; \
      echo "${miss}" >&2; \
      exit 1; \
    fi; \
    set +e; \
    help_out="$(LD_LIBRARY_PATH=/opt/rocm/lib /usr/local/bin/restrata --help 2>&1)"; \
    help_rc=$?; \
    set -e; \
    echo "${help_out}" | head -n 20; \
    if [ "${help_rc}" -ne 0 ] && [ "${help_rc}" -ne 2 ]; then \
      echo "Unexpected exit code ${help_rc} from /usr/local/bin/restrata --help" >&2; \
      exit 1; \
    fi; \
    echo "${help_out}" | grep -qi "usage:"

EXPOSE 8085
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/restrata-entrypoint"]

