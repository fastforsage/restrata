// Isolated, synchronous staging prototype for a selected single-token MoE.
// NOT integrated into an engine. No residency cache, overlap or prefill.
#pragma once
#include "nemotron_moe_hip.hpp"
#include <array>
#include <limits>

namespace restrata::nemotron_hip {
struct HostMatrix { const std::uint8_t* data; size_t bytes; };
struct HostExpert { HostMatrix up, down; float weight; };

// Owns one device allocation. Host views need remain valid only through stage(),
// which uses synchronous copies. run() synchronizes the supplied stream even
// after a launch error before returning. If synchronization fails, device state
// is indeterminate; the caller must handle the failed context before reuse or
// release. This class is single-threaded; the caller must select the same HIP
// device for stage, run and destruction. Input/output/scratch buffers must be
// valid, correctly sized and mutually non-overlapping until run() returns.
class StagedMoe {
    std::uint8_t* buffer_=nullptr;
    const std::uint8_t *shared_up_=nullptr, *shared_down_=nullptr;
    std::array<ExpertView,128> experts_{};
    int embedding_=0, hidden_=0, shared_=0, count_=0;
    size_t bytes_=0;
    static bool matrix_bytes(int rows,int cols,size_t block,size_t& out) {
        if(rows<1 || rows>65536 || cols<1 || cols>65536 || cols%32) return false;
        const size_t stride=size_t(cols/32)*block;
        if(size_t(rows)>std::numeric_limits<size_t>::max()/stride) return false;
        out=size_t(rows)*stride; return true;
    }
    void clear() {
        if(buffer_) hipFree(buffer_);
        buffer_=nullptr; shared_up_=shared_down_=nullptr;
        embedding_=hidden_=shared_=count_=0; bytes_=0;
    }
public:
    StagedMoe()=default;
    ~StagedMoe() { clear(); }
    StagedMoe(const StagedMoe&)=delete;
    StagedMoe& operator=(const StagedMoe&)=delete;
    size_t bytes() const { return bytes_; }
    void discard() { clear(); }
    // Replaces old contents, including on failure. A valid selection must have
    // exact payload sizes and nonnegative finite weights. No data integrity or
    // source-pointer size check is possible here: the caller owns the views.
    hipError_t stage(int embedding,int hidden,int shared,HostMatrix up,HostMatrix down,
                     const HostExpert* experts,int count) {
        clear();
        size_t su,sd,eu,ed;
        if(!matrix_bytes(shared,embedding,34,su) || !matrix_bytes(embedding,shared,34,sd) ||
           !matrix_bytes(hidden,embedding,18,eu) || !matrix_bytes(embedding,hidden,18,ed) ||
           !up.data || !down.data || up.bytes!=su || down.bytes!=sd || !experts || count<1 || count>128)
            return hipErrorInvalidValue;
        size_t total=0;
        auto add=[&](size_t n) { if(n>std::numeric_limits<size_t>::max()-total) return false; total+=n; return true; };
        if(!add(su) || !add(sd)) return hipErrorInvalidValue;
        for(int i=0;i<count;++i) {
            const auto& e=experts[i];
            if(!e.up.data || !e.down.data || e.up.bytes!=eu || e.down.bytes!=ed ||
               !std::isfinite(e.weight) || e.weight<0.f || !add(eu) || !add(ed)) return hipErrorInvalidValue;
        }
        void* allocation=nullptr;
        hipError_t err=hipMalloc(&allocation,total);
        if(err!=hipSuccess) return err;
        buffer_=static_cast<std::uint8_t*>(allocation);
        size_t at=0;
        auto copy=[&](HostMatrix src,const std::uint8_t*& dst) {
            dst=buffer_+at;
            hipError_t result=hipMemcpy(buffer_+at,src.data,src.bytes,hipMemcpyHostToDevice);
            at+=src.bytes; return result;
        };
        err=copy(up,shared_up_); if(err==hipSuccess) err=copy(down,shared_down_);
        for(int i=0;i<count && err==hipSuccess;++i) {
            err=copy(experts[i].up,experts_[i].up);
            if(err==hipSuccess) err=copy(experts[i].down,experts_[i].down);
            experts_[i].weight=experts[i].weight;
        }
        if(err!=hipSuccess) { clear(); return err; }
        embedding_=embedding; hidden_=hidden; shared_=shared; count_=count; bytes_=total;
        return hipSuccess;
    }
    hipError_t run(const float* input,float* output,float* shared_mid,float* expert_mid,float* expert_out,
                   hipStream_t stream) const {
        if(!buffer_) return hipErrorInvalidValue;
        hipError_t err=selected_moe(input,output,embedding_,hidden_,shared_,shared_up_,shared_down_,
                                    experts_.data(),count_,shared_mid,expert_mid,expert_out,stream);
        hipError_t sync=hipStreamSynchronize(stream);
        return err!=hipSuccess ? err : sync;
    }
};
} // namespace restrata::nemotron_hip
