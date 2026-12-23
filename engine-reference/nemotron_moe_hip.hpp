// Experimental single-token quantized matvec for a future Nemotron MoE path.
// NOT registered in the engine; caller owns device memory and synchronization.
// Q4_0 and Q8_0 packed rows match GGUF; activations and output are float32.
#pragma once
#include <hip/hip_runtime.h>
#include <hip/hip_fp16.h>
#include <cstddef>
#include <cmath>
#include <cstdint>
namespace restrata::nemotron_hip {
// A GGML block has two fp16 scale bytes followed by 16 Q4 packed bytes
// or 32 signed Q8 bytes. Q4 low and high nibbles encode two half-blocks.
__host__ __device__ inline int quant_code(const std::uint8_t* block,int j,bool q4) {
    if(q4) return int(j<16 ? (block[2+j]&15) : (block[2+j-16]>>4))-8;
    const unsigned v=block[2+j];
    return v<128 ? int(v) : int(v)-256;
}
// Preserve NaNs instead of silently turning them into zero; the caller still
// needs an explicit device-output finite check before production use.
__host__ __device__ inline float relu_squared(float value) {
    if(value<0.f) value=0.f;
    return value*value;
}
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
        const int q=quant_code(b,j,q4);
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
        if(relu2) v=relu_squared(v);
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
// Adds a single selected expert to the shared branch. Launches and memory
// transfers remain the caller's responsibility; weights were selected on host.
__global__ void weighted_add_kernel(float* output,const float* value,int n,float weight) {
    const int i=int(blockIdx.x*blockDim.x+threadIdx.x);
    if(i<n) output[i]+=weight*value[i];
}
struct ExpertView { const std::uint8_t* up; const std::uint8_t* down; float weight; };
// All matrices, scratch and inputs are device pointers. experts points to a
// host array of already-selected device views; the memory and stream remain
// valid through completion. The input, output, scratch and weight ranges must
// be correctly sized and not overlap. On error no output guarantee is made.
inline hipError_t selected_moe(const float* input,float* output,int embedding,int hidden,int shared_hidden,
                               const std::uint8_t* shared_up,const std::uint8_t* shared_down,
                               const ExpertView* experts,int selected,float* shared_mid,float* expert_mid,
                               float* expert_out,hipStream_t stream) {
    if(!input || !output || !shared_up || !shared_down || !experts || !shared_mid || !expert_mid ||
       !expert_out || embedding<1 || embedding>65536 || embedding%32 || hidden<1 || hidden>65536 ||
       hidden%32 || shared_hidden<1 || shared_hidden>65536 || shared_hidden%32 || selected<1 || selected>128)
        return hipErrorInvalidValue;
    for(int i=0;i<selected;++i)
        if(!experts[i].up || !experts[i].down || !std::isfinite(experts[i].weight) || experts[i].weight<0.f)
            return hipErrorInvalidValue;
    hipError_t err=matvec(shared_up,input,shared_mid,shared_hidden,embedding,false,true,stream);
    if(err!=hipSuccess) return err;
    err=matvec(shared_down,shared_mid,output,embedding,shared_hidden,false,false,stream);
    if(err!=hipSuccess) return err;
    for(int i=0;i<selected;++i) {
        err=matvec(experts[i].up,input,expert_mid,hidden,embedding,true,true,stream);
        if(err!=hipSuccess) return err;
        err=matvec(experts[i].down,expert_mid,expert_out,embedding,hidden,true,false,stream);
        if(err!=hipSuccess) return err;
        hipLaunchKernelGGL(weighted_add_kernel,dim3((embedding+255)/256),dim3(256),0,stream,
                           output,expert_out,embedding,experts[i].weight);
        err=hipGetLastError(); if(err!=hipSuccess) return err;
    }
    return hipSuccess;
}
} // namespace restrata::nemotron_hip
