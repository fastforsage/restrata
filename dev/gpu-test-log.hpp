// Shared diagnostics for opt-in synthetic HIP tests, not a benchmark.
#pragma once
#include <hip/hip_runtime.h>
#include <iostream>
inline void gpu_test_log(const char* phase) {
    int device=-1;
    hipDeviceProp_t prop{};
    const auto get_device=hipGetDevice(&device);
    const auto get_prop=get_device==hipSuccess ? hipGetDeviceProperties(&prop,device) : get_device;
    size_t free_bytes=0,total_bytes=0;
    const auto get_memory=hipMemGetInfo(&free_bytes,&total_bytes);
    std::cout << "[INFO] " << phase;
    if(get_prop==hipSuccess) std::cout << " device=" << device << " name=\"" << prop.name << "\"";
    else std::cout << " device_info_unavailable=" << hipGetErrorString(get_prop);
    if(get_memory==hipSuccess) std::cout << " vram_free_mib=" << (free_bytes>>20) << " vram_total_mib=" << (total_bytes>>20);
    else std::cout << " vram_info_unavailable=" << hipGetErrorString(get_memory);
    std::cout << std::endl;
}
