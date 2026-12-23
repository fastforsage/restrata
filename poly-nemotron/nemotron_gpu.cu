// HIP implementation of the disabled engine draft's MoE bridge.
// This translation unit is compiled for gfx906 but is not registered or used
// until the independently guarded Nemotron engine is enabled.
#include "nemotron_gpu.hpp"
#include "nemotron_moe_runner_hip.hpp"
#include <new>

namespace strata::poly {
int nemotron_gpu_create(const restrata::nemotron::WeightsView& weights,void** result) {
    if(!result) return int(hipErrorInvalidValue);
    *result=nullptr;
    try {
        // Minimal bounded staging; this allocation is outside Engine's arena
        // and its cost must be included in any future VRAM budget.
        auto* runner=new restrata::nemotron_hip::MoeRunner(weights,6,1);
        const hipError_t err=runner->allocate();
        if(err!=hipSuccess) { delete runner; return int(err); }
        *result=runner;
        return int(hipSuccess);
    } catch(const std::bad_alloc&) { return int(hipErrorOutOfMemory); }
      catch(...) { return int(hipErrorUnknown); }
}
int nemotron_gpu_run(void* runner,int layer,const float* input,float* output,void* stream) {
    if(!runner) return int(hipErrorInvalidValue);
    auto serial=[](size_t n,const auto& fn) { for(size_t i=0;i<n;++i) fn(i); };
    return int(static_cast<restrata::nemotron_hip::MoeRunner*>(runner)->run(
        layer,input,output,static_cast<hipStream_t>(stream),serial));
}
void nemotron_gpu_destroy(void* runner) noexcept {
    delete static_cast<restrata::nemotron_hip::MoeRunner*>(runner);
}
}
