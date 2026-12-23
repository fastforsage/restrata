// Experimental synchronous device-resident selected-expert cache. Not an
// engine backend. Requires the caller to select the same HIP device throughout.
// A cache belongs to one immutable GGUF/WeightsView for its entire lifetime;
// layer/expert keys are not sufficient to distinguish different model files.
#pragma once
#include "nemotron_expert_cache.hpp"
#include "nemotron_moe_stage_bridge.hpp"
#include <array>
#include <memory>

namespace restrata::nemotron_hip {
class CachedMoe {
    static constexpr size_t kSharedUp=size_t(3712)*(2688/32)*34;
    static constexpr size_t kSharedDown=size_t(2688)*(3712/32)*34;
    static constexpr size_t kExpertUp=size_t(1856)*(2688/32)*18;
    static constexpr size_t kExpertDown=size_t(2688)*(1856/32)*18;
    static constexpr size_t kShared=kSharedUp+kSharedDown, kExpert=kExpertUp+kExpertDown;
    size_t capacity_;
    restrata::nemotron::ExpertCachePolicy policy_;
    std::uint8_t* buffer_=nullptr;
    bool shared_valid_=false, ready_=false, poisoned_=false;
    int shared_layer_=-1;
    std::array<ExpertView,6> selected_{};
public:
    explicit CachedMoe(size_t slots) : capacity_(slots), policy_(slots) {
        if(slots<6 || slots>128) throw std::invalid_argument("expert cache requires 6..128 slots");
    }
    ~CachedMoe() { if(buffer_) hipFree(buffer_); }
    CachedMoe(const CachedMoe&)=delete;
    CachedMoe& operator=(const CachedMoe&)=delete;
    size_t bytes() const { return buffer_ ? kShared+capacity_*kExpert : 0; }
    hipError_t allocate() {
        if(buffer_ || poisoned_) return hipErrorInvalidValue;
        void* p=nullptr; auto err=hipMalloc(&p,kShared+capacity_*kExpert);
        if(err==hipSuccess) buffer_=static_cast<std::uint8_t*>(p);
        return err;
    }
    // Plan views and weights come from this layer's immutable validated file;
    // exact pointer provenance cannot be established here. Host copies are
    // synchronous. A failed/partial copy invalidates every placement and the
    // shared matrices and poisons the cache; a failed HIP context must be
    // handled by the caller before freeing this object or creating another.
    hipError_t stage(int layer,const restrata::nemotron::MoePlan& plan) {
        ready_=false;
        if(!buffer_ || poisoned_ || layer<0 || layer>=52 || plan.experts.size()!=6 ||
           !plan.shared_up.data || plan.shared_up.bytes!=kSharedUp ||
           !plan.shared_down.data || plan.shared_down.bytes!=kSharedDown) return hipErrorInvalidValue;
        std::vector<restrata::nemotron::ExpertKey> keys;
        try {
            keys.reserve(6);
            for(const auto& e:plan.experts) {
                if(e.selection.index>=128 || !std::isfinite(e.selection.weight) || e.selection.weight<0.f ||
                   !e.up.data || e.up.bytes!=kExpertUp || !e.down.data || e.down.bytes!=kExpertDown)
                    return hipErrorInvalidValue;
                keys.push_back({layer,static_cast<int>(e.selection.index)});
            }
            auto placement=policy_.begin(keys);
            auto copy=[&](void* dst,const auto& view) {
                return hipMemcpy(dst,view.data,view.bytes,hipMemcpyHostToDevice);
            };
            hipError_t err=hipSuccess;
            if(!shared_valid_ || shared_layer_!=layer) {
                err=copy(buffer_,plan.shared_up);
                if(err==hipSuccess) err=copy(buffer_+kSharedUp,plan.shared_down);
            }
            for(size_t i=0;i<placement.size() && err==hipSuccess;++i) {
                auto* up=buffer_+kShared+placement[i].slot*kExpert;
                if(placement[i].upload) {
                    err=copy(up,plan.experts[i].up);
                    if(err==hipSuccess) err=copy(up+kExpertUp,plan.experts[i].down);
                }
                selected_[i]={up,up+kExpertUp,plan.experts[i].selection.weight};
            }
            if(err!=hipSuccess) { policy_.finish(false); shared_valid_=false; poisoned_=true; return err; }
            policy_.finish(true); shared_valid_=true; shared_layer_=layer; ready_=true;
            return hipSuccess;
        } catch(const std::bad_alloc&) { return hipErrorOutOfMemory; }
          catch(const std::invalid_argument&) { return hipErrorInvalidValue; }
          catch(const std::logic_error&) { poisoned_=true; return hipErrorUnknown; }
    }
    // The output and scratch buffers are distinct, valid device ranges. Any
    // failure poisons this object: device state may be indeterminate, so no
    // retry or reuse is permitted; release only after handling the context.
    hipError_t run(const float* input,float* output,float* shared_mid,float* expert_mid,float* expert_out,
                   hipStream_t stream) {
        if(!ready_ || poisoned_) return hipErrorInvalidValue;
        auto err=selected_moe(input,output,2688,1856,3712,buffer_,buffer_+kSharedUp,
                              selected_.data(),6,shared_mid,expert_mid,expert_out,stream);
        auto sync=hipStreamSynchronize(stream);
        if(err==hipSuccess) err=sync;
        if(err!=hipSuccess) { ready_=false; poisoned_=true; }
        return err;
    }
};
} // namespace restrata::nemotron_hip
