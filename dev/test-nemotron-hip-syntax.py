#!/usr/bin/env python3
"""Host-only C++ syntax check via a HIP shim; does not compile/run GPU code."""
from pathlib import Path
import subprocess
import sys
import tempfile
root=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as d:
    d=Path(d); (d/'hip').mkdir()
    (d/'hip/hip_runtime.h').write_text(r'''
#pragma once
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <cmath>
inline float rsqrtf(float v) { return 1.f/std::sqrt(v); }
#define __host__
#define __device__
#define __global__
#define __shared__
inline void __syncthreads() {}
struct dim3 { unsigned x; explicit dim3(unsigned n=1):x(n){} };
inline dim3 blockIdx, blockDim, threadIdx;
using hipStream_t=void*; using hipError_t=int;
constexpr hipError_t hipSuccess=0, hipErrorInvalidValue=1, hipErrorOutOfMemory=2, hipErrorUnknown=3;
struct hipDeviceProp_t { char name[256]{}; };
inline int hipGetDevice(int* id) { *id=0; return 0; }
inline int hipGetDeviceProperties(hipDeviceProp_t*,int) { return 0; }
inline std::size_t fake_free_bytes=std::size_t(3637)<<20;
inline int hipMemGetInfo(std::size_t* free_bytes,std::size_t* total_bytes) { *free_bytes=*total_bytes=fake_free_bytes; return 0; }
inline int fake_allocs=0, fake_copies=0, fake_fail_copy=0, fake_fail_malloc=0, fake_sync=0;
inline int fake_malloc_calls=0, fake_fail_malloc_at=0;
inline hipError_t fake_launch_error=hipSuccess, fake_sync_result=hipSuccess;
inline void* fake_last=nullptr;
enum hipMemcpyKind { hipMemcpyHostToDevice, hipMemcpyDeviceToHost };
inline hipError_t hipMalloc(void** p,std::size_t n) {
    ++fake_malloc_calls;
    if(fake_fail_malloc || (fake_fail_malloc_at && fake_malloc_calls==fake_fail_malloc_at)) return hipErrorOutOfMemory;
    *p=std::malloc(n); if(!*p) return hipErrorOutOfMemory;
    fake_last=*p; ++fake_allocs; return hipSuccess;
}
inline hipError_t hipFree(void* p) { if(p) { std::free(p); --fake_allocs; fake_last=nullptr; } return hipSuccess; }
inline hipError_t hipMemcpy(void* dst,const void* src,std::size_t n,hipMemcpyKind) {
    ++fake_copies; if(fake_fail_copy && fake_copies==fake_fail_copy) return hipErrorUnknown;
    std::memcpy(dst,src,n); return hipSuccess;
}
inline hipError_t hipDeviceSynchronize() { return 0; }
inline hipError_t hipStreamSynchronize(hipStream_t) { ++fake_sync; return fake_sync_result; }
inline hipError_t hipGetLastError() { return fake_launch_error; }
inline const char* hipGetErrorString(hipError_t) { return "shim"; }
#define hipLaunchKernelGGL(kernel,grid,block,shared,stream,...) \
    do { (void)(grid); (void)(block); (void)(shared); (void)(stream); if (false) kernel(__VA_ARGS__); } while(0)
''')
    (d/'hip/hip_fp16.h').write_text('''#pragma once\nstruct __half { unsigned short bits; };\ninline float __half2float(const __half&) { return 0.f; }\n''')
    # The full GPU test includes the GGUF-backed cache bridge and therefore
    # requires PolyStrata headers; the other standalone tests do not.
    subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsyntax-only','-I',str(d),
                    str(root/'dev/test-mamba2-hip.cpp')],check=True)
    if len(sys.argv)>1:
        poly=Path(sys.argv[1]).resolve()
        subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsyntax-only','-I',str(d),
                        '-I',str(poly/'engine/include'),str(root/'dev/test-nemotron-moe-hip.cpp')],check=True)
    subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-I',str(d),
                    str(root/'dev/test-nemotron-quant-code.cpp'),'-o',str(d/'codes')],check=True)
    subprocess.run([str(d/'codes')],check=True)
    subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-I',str(d),
                    str(root/'dev/test-nemotron-hip-contract.cpp'),'-o',str(d/'contract')],check=True)
    subprocess.run([str(d/'contract')],check=True)
    subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-I',str(d),
                    str(root/'dev/test-nemotron-stage-hip.cpp'),'-o',str(d/'stage')],check=True)
    subprocess.run([str(d/'stage')],check=True)
    if len(sys.argv)>1:
        if len(sys.argv)!=2: raise SystemExit('usage: test-nemotron-hip-syntax.py [PolyStrata checkout]')
        poly=Path(sys.argv[1]).resolve()
        subprocess.run(['c++','-std=c++17','-O2','-Wall','-Wextra','-Werror','-pthread',
                        '-fsanitize=undefined','-fno-sanitize-recover=all','-I',str(d),'-I',str(root/'engine-reference'),'-I',str(poly/'engine/include'),
                        str(root/'dev/nemotron-stage-plan.cpp'),'-o',str(d/'plan')],check=True)
        subprocess.run([sys.executable,str(root/'dev/test-nemotron-stage-plan.py'),str(d/'plan'),str(poly)],check=True)
print('Nemotron HIP prototype host syntax, quant code and invalid-input and mocked staging tests OK; no HIP compilation or GPU execution')
