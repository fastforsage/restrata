// Experimental single-sequence, single-token Mamba2 HIP primitives.
// Not registered in any inference path. Caller owns all buffers and stream.
// No projection / snapshots / batching; do not use as a production backend.
#pragma once
#include <hip/hip_runtime.h>
#include <cmath>
#include <cstddef>

namespace restrata::mamba2_hip {
struct Shape { int heads, head_dim, groups, state, width; };

__device__ inline float silu(float x) {
    return x >= 0.f ? x / (1.f + expf(-x)) : x * expf(x) / (1.f + expf(x));
}
__global__ void conv_kernel(const float* input, const float* weight, const float* bias,
                            float* history, float* xbc, int channels, int width) {
    int ch=int(blockIdx.x*blockDim.x+threadIdx.x);
    if (ch>=channels) return;
    int n=width-1;
    float v=bias ? bias[ch] : 0.f;
    for (int k=0;k<n;k++) v+=history[size_t(ch)*n+k]*weight[size_t(ch)*width+k];
    v+=input[ch]*weight[size_t(ch)*width+n];
    for (int k=1;k<n;k++) history[size_t(ch)*n+k-1]=history[size_t(ch)*n+k];
    if (n) history[size_t(ch)*n+n-1]=input[ch];
    xbc[ch]=silu(v);
}
__global__ void scan_kernel(const float* xbc, const float* dt, const float* bias,
                            const float* a, const float* d, float* state, float* y, Shape s) {
    int i=int(blockIdx.x*blockDim.x+threadIdx.x);
    int inner=s.heads*s.head_dim;
    if (i>=inner) return;
    int head=i/s.head_dim, group=head/(s.heads/s.groups);
    float dt0=dt[head]+bias[head];
    float delta=dt0>20.f ? dt0 : log1pf(expf(dt0));
    float decay=expf(delta*a[head]), x=xbc[i], sum=d[head]*x;
    for (int n=0;n<s.state;n++) {
        size_t ix=size_t(i)*s.state+n;
        float v=state[ix]*decay + delta*x*xbc[inner+group*s.state+n];
        state[ix]=v;
        sum+=v*xbc[inner+s.groups*s.state+group*s.state+n];
    }
    y[i]=sum;
}
__global__ void gated_norm_kernel(const float* y, const float* z, const float* weight,
                                  float* out, int width, float epsilon) {
    __shared__ float partial[256];
    int group=int(blockIdx.x), tid=int(threadIdx.x);
    float sum=0.f;
    for (int i=tid;i<width;i+=blockDim.x) {
        int j=group*width+i;
        float v=y[j]*silu(z[j]);
        out[j]=v;
        sum+=v*v;
    }
    partial[tid]=sum;
    __syncthreads();
    for (int stride=blockDim.x/2;stride;stride>>=1) {
        if (tid<stride) partial[tid]+=partial[tid+stride];
        __syncthreads();
    }
    float inv=rsqrtf(partial[0]/width+epsilon);
    for (int i=tid;i<width;i+=blockDim.x) {
        int j=group*width+i;
        out[j]*=inv*weight[j];
    }
}
// All pointers are device allocations; scratch_xbc has channels and scratch_y
// has inner floats. States must be exclusive to one sequence and initialized.
inline hipError_t step(Shape s, const float* input, const float* z, const float* dt,
                       const float* conv, const float* conv_bias, const float* dt_bias,
                       const float* a, const float* d, const float* norm, float epsilon,
                       float* conv_state, float* scan_state, float* scratch_xbc, float* scratch_y,
                       float* out, hipStream_t stream) {
    if (s.heads<=0 || s.head_dim<=0 || s.groups<=0 || s.state<=0 || s.width<=0 ||
        s.heads>4096 || s.head_dim>4096 || s.groups>4096 || s.state>4096 || s.width>4096 ||
        s.heads%s.groups || !std::isfinite(epsilon) || epsilon<=0.f ||
        !input || !z || !dt || !conv || !dt_bias || !a || !d || !norm || !scan_state ||
        !scratch_xbc || !scratch_y || !out || (s.width>1 && !conv_state)) return hipErrorInvalidValue;
    const long long inner64=1LL*s.heads*s.head_dim;
    const long long channels64=inner64+2LL*s.groups*s.state;
    if (inner64>1048576 || channels64>2097152 || inner64*s.state>16777216 || channels64*s.width>16777216)
        return hipErrorInvalidValue;
    int inner=int(inner64), channels=int(channels64);
    hipLaunchKernelGGL(conv_kernel,dim3((channels+255)/256),dim3(256),0,stream,
                       input,conv,conv_bias,conv_state,scratch_xbc,channels,s.width);
    hipError_t err=hipGetLastError(); if (err!=hipSuccess) return err;
    hipLaunchKernelGGL(scan_kernel,dim3((inner+255)/256),dim3(256),0,stream,
                       scratch_xbc,dt,dt_bias,a,d,scan_state,scratch_y,s);
    err=hipGetLastError(); if (err!=hipSuccess) return err;
    hipLaunchKernelGGL(gated_norm_kernel,dim3(s.groups),dim3(256),0,stream,
                       scratch_y,z,norm,out,inner/s.groups,epsilon);
    return hipGetLastError();
}
} // namespace restrata::mamba2_hip
