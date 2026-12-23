// Experimental single-token quantized matvec for a future Nemotron MoE path.
// NOT registered in the engine; caller owns device memory and synchronization.
// Q4_0 and Q8_0 packed rows match GGUF; activations and output are float32.
#pragma once
#include <hip/hip_runtime.h>
#include <hip/hip_fp16.h>
#include <cstddef>
#include <cstdint>
namespace restrata::nemotron_hip {
__global__ void matvec_kernel(const std::uint8_t* matrix,const float* input,float* output,
                              int rows,int cols,int block_bytes,bool q4,bool relu2) {
    const int row=int(blockIdx.x), tid=int(threadIdx.x);
    if(row>=rows) return;
    const std::uint8_t* base=matrix+size_t(row)*(cols/32)*block_bytes;
    float sum=0.f;
    for(int i=tid;i<cols;i+=blockDim.x) {
        const std::uint8_t* b=base+size_t(i/32)*block_bytes;
        const float scale=__half2float(*reinterpret_cast<const __half*>(b));
        const int j=i%32;
        const int q=q4 ? int(j<16 ? (b[2+j]&15) : (b[2+j-16]>>4))-8
                       : int(static_cast<std::int8_t>(b[2+j]));
        sum+=scale*float(q)*input[i];
    }
    __shared__ float partial[256];
    partial[tid]=sum; __syncthreads();
    for(int stride=128;stride>0;stride>>=1) {
        if(tid<stride) partial[tid]+=partial[tid+stride];
        __syncthreads();
    }
    if(tid==0) {
        float v=partial[0];
        if(relu2) { v=v>0.f ? v : 0.f; v*=v; }
        output[row]=v;
    }
}
// Caller supplies matrix bytes of rows*(cols/32)*(q4?18:34), cols float
// inputs, and rows float outputs on device. No aliasing or concurrent writes.
inline hipError_t matvec(const std::uint8_t* matrix,const float* input,float* output,
                         int rows,int cols,bool q4,bool relu2,hipStream_t stream) {
    if(!matrix || !input || !output || rows<1 || rows>262144 || cols<1 || cols>65536 || cols%32)
        return hipErrorInvalidValue;
    hipLaunchKernelGGL(matvec_kernel,dim3(rows),dim3(256),0,stream,matrix,input,output,
                       rows,cols,q4?18:34,q4,relu2);
    return hipGetLastError();
}
} // namespace restrata::nemotron_hip
