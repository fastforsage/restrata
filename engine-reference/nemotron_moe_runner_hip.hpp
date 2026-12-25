// Experimental, synchronous single-token GGUF -> host routing -> cached HIP
// MoE bridge. Not registered with the engine; correctness and performance on
// real weights/GPU remain unverified.
#pragma once
#include "nemotron_moe_cache_hip.hpp"
#include <array>
#include <new>
#include <cstdio>
#include <cstring>

namespace restrata::nemotron_hip {
// The immutable WeightsView and its mapped file must outlive this object.
// Use one thread, one HIP device and one stream, and keep the input/output
// device ranges distinct and valid. The caller owns device context failures;
// no operation on this runner may follow an error. The runner's lifetime must
// end before its model view is destroyed.
class MoeRunner {
    static constexpr size_t kEmbedding=2688, kHidden=1856, kShared=3712;
    const restrata::nemotron::WeightsView& weights_;
    CachedMoe cache_;
    float* scratch_=nullptr;
    bool ready_=false, failed_=false;
    size_t completed_=0;
    const char* error_="none";
public:
    MoeRunner(const restrata::nemotron::WeightsView& weights,size_t expert_slots,size_t shared_slots=1)
        : weights_(weights),cache_(expert_slots,shared_slots) {}
    const char* last_error() const noexcept { return error_; }
    ~MoeRunner() { if(scratch_) hipFree(scratch_); }
    MoeRunner(const MoeRunner&)=delete;
    MoeRunner& operator=(const MoeRunner&)=delete;
    // Allocation is one-shot: after any failure the object cannot be reused.
    hipError_t allocate() {
        if(ready_ || failed_) return hipErrorInvalidValue;
        auto err=cache_.allocate();
        if(err!=hipSuccess) { failed_=true; return err; }
        void* p=nullptr;
        err=hipMalloc(&p,(kShared+kHidden+kEmbedding)*sizeof(float));
        if(err!=hipSuccess) { failed_=true; return err; }
        scratch_=static_cast<float*>(p); ready_=true;
        return hipSuccess;
    }
    // read the exact normalized input used by the GPU, then route on CPU.
    // run_threads must invoke every requested index once and join workers;
    // it must not throw or return while any callback is still executing.
    template<class Runner>
    hipError_t run(int layer,const float* input,float* output,hipStream_t stream,Runner run_threads) {
        if(!ready_ || failed_) { error_="runner unavailable"; return hipErrorInvalidValue; }
        if(!input || !output || input==output) { failed_=true; error_="invalid buffers"; return hipErrorInvalidValue; }
        const char* phase="stream synchronize";
        try {
            auto err=hipStreamSynchronize(stream);
            if(err!=hipSuccess) { failed_=true; error_=phase; return err; }
            phase="input allocation";
            std::vector<float> host(kEmbedding);
            phase="input copy";
            err=hipMemcpy(host.data(),input,kEmbedding*sizeof(float),hipMemcpyDeviceToHost);
            if(err!=hipSuccess) { failed_=true; error_=phase; return err; }
            phase="routing or weights";
            auto plan=restrata::nemotron::plan_moe(weights_,layer,host,run_threads,true);
            phase="cache stage";
            err=cache_.stage_checked(weights_,plan);
            if(err==hipSuccess) {
                phase="MoE compute or output check";
                err=cache_.run(input,output,scratch_,scratch_+kShared,scratch_+kShared+kHidden,stream);
            }
            if(err!=hipSuccess) { failed_=true; error_=phase; }
            else if(layer==51 && ++completed_%16==0) {
                // Cumulative stages include prefill and decode since load.
                std::fprintf(stderr,"[nemotron] cache_stats tokens=%zu hits=%zu misses=%zu shared_hits=%zu shared_misses=%zu uploaded_bytes=%zu\n",
                             completed_,cache_.hits(),cache_.misses(),cache_.shared_hits(),cache_.shared_misses(),cache_.uploaded());
            }
            return err;
        } catch(const std::bad_alloc&) { failed_=true; error_=phase; return hipErrorOutOfMemory; }
          catch(const std::exception& e) {
              failed_=true;
              const char* what=e.what();
              if(std::strcmp(what,"Nemotron MoE: nonfinite input")==0) error_="routing: nonfinite input";
              else if(std::strcmp(what,"nonfinite router value")==0) error_="routing: nonfinite router value";
              else if(std::strcmp(what,"nonfinite router score")==0) error_="routing: nonfinite router score";
              else if(std::strcmp(what,"ambiguous top-k boundary")==0) error_="routing: ambiguous top-k";
              else error_=phase;
              return hipErrorInvalidValue;
          } catch(...) { failed_=true; error_=phase; return hipErrorUnknown; }
    }
};
} // namespace restrata::nemotron_hip
