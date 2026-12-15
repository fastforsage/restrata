#!/usr/bin/env bash
# Compare our scalar reference to the pinned PolyStrata ggml CPU operators.
set -euo pipefail
src="${1:?path to PolyStrata checkout}"
root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cp -a "$src/engine/third_party/strata-llama/ggml" "$tmp/ggml"
# The upstream vendored subset excludes examples and this pkg-config template.
touch "$tmp/ggml/ggml.pc.in"
cmake -S "$tmp/ggml" -B "$tmp/build" -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF \
  -DGGML_BUILD_TESTS=OFF -DGGML_BUILD_EXAMPLES=OFF -DBUILD_SHARED_LIBS=OFF >/dev/null
cmake --build "$tmp/build" --parallel "${JOBS:-4}" >/dev/null
c++ -std=c++17 -O2 -Wall -Wextra -Werror -I"$tmp/ggml/include" \
  "$root/dev/test-mamba2-ggml.cpp" -Wl,--start-group "$tmp"/build/src/libggml*.a \
  -Wl,--end-group -lpthread -ldl -lm -o "$tmp/test"
"$tmp/test"
