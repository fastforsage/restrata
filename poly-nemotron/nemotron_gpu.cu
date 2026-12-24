// HIP implementation of the disabled engine draft's MoE bridge.
// This translation unit is compiled for gfx906 but is not registered or used
// until the independently guarded Nemotron engine is enabled.
#include "nemotron_gpu.hpp"
#include "nemotron_moe_runner_hip.hpp"
#include "nemotron_cache_budget.hpp"
#include <cstdio>
#include <new>

namespace strata::poly {
int nemotron_gpu_create(const restrata::nemotron::WeightsView& weights,void** result,size_t reserve_mib) {
    if(!result) return int(hipErrorInvalidValue);
    *result=nullptr;
    size_t free_bytes=0,total_bytes=0;
    auto err=hipMemGetInfo(&free_bytes,&total_bytes);
    if(err!=hipSuccess) return int(err);
    auto sizing=restrata::nemotron::size_cache(free_bytes,reserve_mib);
    if(!sizing.experts) {
        std::fprintf(stderr,"[nemotron] insufficient free VRAM for cache and safety margin (free=%zu MiB)\n",free_bytes>>20);
        return int(hipErrorOutOfMemory);
    }
    try {
        for (;;) {
            auto* runner=new restrata::nemotron_hip::MoeRunner(weights,sizing.experts,sizing.shared);
            err=runner->allocate();
            if(err==hipSuccess) {
                std::fprintf(stderr,"[nemotron] experimental MoE cache: experts=%zu shared=%zu payload=%zu MiB; free-before=%zu MiB total=%zu MiB; reserve=%zu MiB plus 2048 MiB engine margin\n",
                             sizing.experts,sizing.shared,sizing.bytes>>20,free_bytes>>20,total_bytes>>20,std::max<size_t>(reserve_mib,1536));
                *result=runner;
                return int(hipSuccess);
            }
            delete runner;
            if(err!=hipErrorOutOfMemory || (sizing.experts==6 && sizing.shared==1)) return int(err);
            // Retry only allocation failure, never a failed execution or context.
            (void)hipGetLastError();
            if(sizing.experts>6) sizing.experts=std::max<size_t>(6,sizing.experts/2);
            else sizing.shared=std::max<size_t>(1,sizing.shared/2);
            sizing.bytes=sizing.experts*restrata::nemotron::expert_bytes+sizing.shared*restrata::nemotron::shared_bytes;
        }
    } catch(const std::bad_alloc&) { return int(hipErrorOutOfMemory); }
      catch(...) { return int(hipErrorUnknown); }
}
int nemotron_gpu_run(void* runner,int layer,const float* input,float* output,void* stream) {
    if(!runner) return int(hipErrorInvalidValue);
    auto serial=[](size_t n,const auto& fn) { for(size_t i=0;i<n;++i) fn(i); };
    return int(static_cast<restrata::nemotron_hip::MoeRunner*>(runner)->run(
        layer,input,output,static_cast<hipStream_t>(stream),serial));
}
const char* nemotron_gpu_error(void* runner) noexcept {
    return runner ? static_cast<restrata::nemotron_hip::MoeRunner*>(runner)->last_error() : "runner missing";
}
void nemotron_gpu_destroy(void* runner) noexcept {
    delete static_cast<restrata::nemotron_hip::MoeRunner*>(runner);
}
}
