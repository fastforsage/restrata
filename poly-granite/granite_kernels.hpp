#pragma once
#include <cstddef>
namespace strata::poly {
int granite_scale(float* x, size_t n, float factor, void* stream);
// Single sequence; work and state are device pointers. Returns 0 on successful launch.
int granite_mamba_step(int heads, int head_dim, int groups, int state, int width,
                       const float* xbc, const float* z, const float* dt,
                       const float* conv, const float* conv_bias, const float* dt_bias,
                       const float* a, const float* d, const float* norm, float epsilon,
                       float* conv_state, float* scan_state, float* scratch_xbc, float* scratch_y,
                       float* out, void* stream);
}
