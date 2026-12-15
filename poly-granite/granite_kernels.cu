// HIP-only prototype; linked into the experimental Granite path.
#include "granite_kernels.hpp"
#include "../../../engine-reference/mamba2_hip.hpp"
namespace strata::poly {
__global__ void granite_scale_kernel(float* x, size_t n, float factor) {
    size_t i=size_t(blockIdx.x)*blockDim.x+threadIdx.x;
    if (i<n) x[i]*=factor;
}
int granite_scale(float* x, size_t n, float factor, void* stream) {
    hipLaunchKernelGGL(granite_scale_kernel,dim3((n+255)/256),dim3(256),0,(hipStream_t)stream,x,n,factor);
    return int(hipGetLastError());
}
int granite_mamba_step(int heads, int head_dim, int groups, int state, int width,
                       const float* xbc, const float* z, const float* dt,
                       const float* conv, const float* conv_bias, const float* dt_bias,
                       const float* a, const float* d, const float* norm, float epsilon,
                       float* conv_state, float* scan_state, float* scratch_xbc, float* scratch_y,
                       float* out, void* stream) {
    return int(restrata::mamba2_hip::step({heads,head_dim,groups,state,width},xbc,z,dt,
        conv,conv_bias,dt_bias,a,d,norm,epsilon,conv_state,scan_state,scratch_xbc,scratch_y,
        out,(hipStream_t) stream));
}
}
