#!/usr/bin/env python3
"""Host-only C++ syntax check via a HIP shim; does not compile/run GPU code."""
from pathlib import Path
import subprocess
import tempfile
root=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as d:
    d=Path(d); (d/'hip').mkdir()
    (d/'hip/hip_runtime.h').write_text(r'''
#pragma once
#include <cstddef>
#define __host__
#define __device__
#define __global__
#define __shared__
inline void __syncthreads() {}
struct dim3 { unsigned x; explicit dim3(unsigned n=1):x(n){} };
inline dim3 blockIdx, blockDim, threadIdx;
using hipStream_t=void*; using hipError_t=int;
constexpr hipError_t hipSuccess=0, hipErrorInvalidValue=1;
enum hipMemcpyKind { hipMemcpyHostToDevice, hipMemcpyDeviceToHost };
inline hipError_t hipMalloc(void**,std::size_t) { return 0; }
inline hipError_t hipFree(void*) { return 0; }
inline hipError_t hipMemcpy(void*,const void*,std::size_t,hipMemcpyKind) { return 0; }
inline hipError_t hipDeviceSynchronize() { return 0; }
inline hipError_t hipGetLastError() { return 0; }
inline const char* hipGetErrorString(hipError_t) { return "shim"; }
#define hipLaunchKernelGGL(kernel,grid,block,shared,stream,...) \
    do { (void)(grid); (void)(block); (void)(shared); (void)(stream); kernel(__VA_ARGS__); } while(0)
''')
    (d/'hip/hip_fp16.h').write_text('''#pragma once\nstruct __half { unsigned short bits; };\ninline float __half2float(const __half&) { return 0.f; }\n''')
    subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsyntax-only','-I',str(d),
                    str(root/'dev/test-nemotron-moe-hip.cpp')],check=True)
    subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-I',str(d),
                    str(root/'dev/test-nemotron-quant-code.cpp'),'-o',str(d/'codes')],check=True)
    subprocess.run([str(d/'codes')],check=True)
    subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-I',str(d),
                    str(root/'dev/test-nemotron-hip-contract.cpp'),'-o',str(d/'contract')],check=True)
    subprocess.run([str(d/'contract')],check=True)
print('Nemotron HIP prototype host syntax, quant code and invalid-input contract tests OK; no HIP compilation or GPU execution')
