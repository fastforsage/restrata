// Experimental synchronous device-resident selected-expert cache. Not an
// engine backend. Requires the caller to select the same HIP device throughout.
// A cache belongs to one immutable GGUF/WeightsView for its entire lifetime;
// layer/expert keys are not sufficient to distinguish different model files.
// The cache compares the WeightsView identity, which must remain alive for the
// cache lifetime; pointer reuse after destruction cannot be detected.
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
    size_t capacity_, shared_capacity_;
    restrata::nemotron::ExpertCachePolicy policy_;
    std::uint8_t* buffer_=nullptr;
    const void* owner_=nullptr; // identity only; never dereferenced
    bool ready_=false, poisoned_=false;
    std::array<int,23> shared_layers_{};  // -1 is empty
    std::array<size_t,23> shared_order_{}; // least to most recent
    size_t active_shared_=0;
    size_t hits_=0, misses_=0, shared_hits_=0, shared_misses_=0, uploaded_=0;
    std::array<ExpertView,6> selected_{};
public:
    explicit CachedMoe(size_t slots,size_t shared_slots=1)
        : capacity_(slots), shared_capacity_(shared_slots), policy_(slots) {
        if(slots<6 || slots>512 || shared_slots<1 || shared_slots>23)
            throw std::invalid_argument("expert cache requires 6..512 expert and 1..23 shared slots");
        shared_layers_.fill(-1);
        for(size_t i=0;i<shared_capacity_;++i) shared_order_[i]=i;
    }
    ~CachedMoe() { if(buffer_) hipFree(buffer_); }
    CachedMoe(const CachedMoe&)=delete;
    CachedMoe& operator=(const CachedMoe&)=delete;
    size_t bytes() const { return buffer_ ? shared_capacity_*kShared+capacity_*kExpert : 0; }
    size_t hits() const { return hits_; }
    size_t misses() const { return misses_; }
    size_t shared_hits() const { return shared_hits_; }
    size_t shared_misses() const { return shared_misses_; }
    size_t uploaded() const { return uploaded_; }
    hipError_t allocate() {
        if(buffer_ || poisoned_) return hipErrorInvalidValue;
        void* p=nullptr; auto err=hipMalloc(&p,shared_capacity_*kShared+capacity_*kExpert);
        if(err==hipSuccess) buffer_=static_cast<std::uint8_t*>(p);
        return err;
    }
    // Plan views and weights come from this layer's immutable validated file;
    // exact pointer provenance cannot be established here. Host copies are
    // synchronous. A failed/partial copy invalidates every placement and the
    // shared matrices and poisons the cache; a failed HIP context must be
    // handled by the caller before freeing this object or creating another.
    hipError_t stage(const restrata::nemotron::MoePlan& plan) {
        ready_=false;
        const int layer=plan.layer;
        if(!buffer_ || poisoned_ || !plan.owner || (owner_ && owner_!=plan.owner) ||
           layer<0 || layer>=52 || plan.experts.size()!=6 ||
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
            size_t shared_slot=shared_capacity_;
            for(size_t i=0;i<shared_capacity_;++i)
                if(shared_layers_[i]==layer) { shared_slot=i; break; }
            const bool shared_upload=shared_slot==shared_capacity_;
            if(shared_upload) {
                for(size_t i=0;i<shared_capacity_;++i)
                    if(shared_layers_[shared_order_[i]]<0) { shared_slot=shared_order_[i]; break; }
                if(shared_slot==shared_capacity_) shared_slot=shared_order_[0];
            }
            auto* shared_ptr=buffer_+shared_slot*kShared;
            hipError_t err=hipSuccess;
            if(shared_upload) {
                err=copy(shared_ptr,plan.shared_up);
                if(err==hipSuccess) err=copy(shared_ptr+kSharedUp,plan.shared_down);
            }
            for(size_t i=0;i<placement.size() && err==hipSuccess;++i) {
                auto* up=buffer_+shared_capacity_*kShared+placement[i].slot*kExpert;
                if(placement[i].upload) {
                    err=copy(up,plan.experts[i].up);
                    if(err==hipSuccess) err=copy(up+kExpertUp,plan.experts[i].down);
                }
                selected_[i]={up,up+kExpertUp,plan.experts[i].selection.weight};
            }
            if(err!=hipSuccess) { policy_.finish(false); shared_layers_.fill(-1); poisoned_=true; return err; }
            policy_.finish(true);
            if(shared_upload) { ++shared_misses_; uploaded_+=kShared; }
            else ++shared_hits_;
            for(const auto& pick:placement) {
                if(pick.upload) { ++misses_; uploaded_+=kExpert; } else ++hits_;
            }
            shared_layers_[shared_slot]=layer;
            auto first=shared_order_.begin(), last=first+shared_capacity_;
            auto it=std::find(first,last,shared_slot);
            if(it==last) { poisoned_=true; return hipErrorUnknown; }
            std::rotate(it,it+1,last);
            owner_=plan.owner; active_shared_=shared_slot; ready_=true;
            return hipSuccess;
        } catch(const std::bad_alloc&) { return hipErrorOutOfMemory; }
          catch(const std::invalid_argument&) { return hipErrorInvalidValue; }
          catch(const std::logic_error&) { poisoned_=true; return hipErrorUnknown; }
    }
    // Preferred boundary for GGUF-backed callers: do not dereference the
    // plan's identity pointer; validate against the explicit live view. The
    // unchecked stage() remains for synthetic/custom-buffer diagnostics.
    hipError_t stage_checked(const restrata::nemotron::WeightsView& w,
                             const restrata::nemotron::MoePlan& plan) {
        ready_=false;
        try {
            if(!restrata::nemotron::plan_matches_weights(plan,w)) return hipErrorInvalidValue;
            return stage(plan);
        } catch(const std::bad_alloc&) { return hipErrorOutOfMemory; }
          catch(const std::exception&) { return hipErrorInvalidValue; }
    }
    // The output and scratch buffers are distinct, valid device ranges. Any
    // failure or non-finite result poisons this object; no retry or reuse is
    // permitted. Handle a failed device context before releasing the object.
    hipError_t run(const float* input,float* output,float* shared_mid,float* expert_mid,float* expert_out,
                   hipStream_t stream) {
        if(!ready_ || poisoned_) return hipErrorInvalidValue;
        const auto* shared=buffer_+active_shared_*kShared;
        auto err=selected_moe(input,output,2688,1856,3712,shared,shared+kSharedUp,
                              selected_.data(),6,shared_mid,expert_mid,expert_out,stream);
        auto sync=hipStreamSynchronize(stream);
        if(err==hipSuccess) err=sync;
        // The prototype already synchronizes each token. Copy the complete
        // output back and reject NaN/Inf instead of silently caching a bad
        // result. This conservative diagnostic is not a performance design.
        if(err==hipSuccess) {
            std::array<float,2688> checked{};
            err=hipMemcpy(checked.data(),output,checked.size()*sizeof(float),hipMemcpyDeviceToHost);
            if(err==hipSuccess) for(float value:checked)
                if(!std::isfinite(value)) { err=hipErrorUnknown; break; }
        }
        if(err!=hipSuccess) { ready_=false; poisoned_=true; }
        return err;
    }
};
} // namespace restrata::nemotron_hip
