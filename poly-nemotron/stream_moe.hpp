// Slow, bounded CPU diagnostic for one *validated* Nemotron MoE block.
// Directly reads quantized rows from GGUF views. No batching, pre-norm,
// residual, GPU, registered engine integration, or full-model inference.
#pragma once
#include "weights.hpp"
#include "quant_moe.hpp"
#include <cmath>
#include <cstring>
#include <exception>
#include <mutex>
#include <stdexcept>
#include <string>
#include <vector>

namespace restrata::nemotron {
inline float read_f32_le(const std::uint8_t* b) {
    const std::uint32_t bits=std::uint32_t(b[0]) | (std::uint32_t(b[1])<<8) |
                             (std::uint32_t(b[2])<<16) | (std::uint32_t(b[3])<<24);
    float out; static_assert(sizeof(out)==sizeof(bits),"32-bit float required");
    std::memcpy(&out,&bits,sizeof(out)); return out;
}
// A staging plan borrows immutable mmap views from WeightsView. It does not
// own the file, allocate GPU memory, copy bytes, or synchronize a stream.
// The file must not be changed/truncated and w must outlive every view/copy.
struct ExpertSlice { Selected selection; RowView up, down; };
struct MoePlan {
    int layer;
    const void* owner; // identity only; WeightsView must outlive the cache and all borrowed views
    RowView shared_up, shared_down;
    std::vector<ExpertSlice> experts;
};

// Verify that a mutable plan still names exactly the views of this live,
// previously validated GGUF. This checks identity and placement, not routing
// correctness, payload integrity, concurrent mutation, or object lifetime.
inline bool plan_matches_weights(const MoePlan& plan, const WeightsView& w) {
    if(plan.owner!=&w || plan.layer<0 || plan.layer>=52 ||
       w.layout().blocks[static_cast<size_t>(plan.layer)]!=BlockKind::Moe || plan.experts.size()!=6)
        return false;
    auto same=[](RowView a,RowView b) { return a.data==b.data && a.bytes==b.bytes; };
    const auto p="blk."+std::to_string(plan.layer)+".";
    if(!same(plan.shared_up,w.matrix(p+"ffn_up_shexp.weight")) ||
       !same(plan.shared_down,w.matrix(p+"ffn_down_shexp.weight"))) return false;
    bool seen[128]{};
    for(const auto& e:plan.experts) {
        if(e.selection.index>=128 || seen[e.selection.index] || !std::isfinite(e.selection.weight) || e.selection.weight<0.f)
            return false;
        seen[e.selection.index]=true;
        const int expert=static_cast<int>(e.selection.index);
        if(!same(e.up,w.matrix(p+"ffn_up_exps.weight",expert)) ||
           !same(e.down,w.matrix(p+"ffn_down_exps.weight",expert))) return false;
    }
    return true;
}

// Runner must call each index once and join before returning, matching
// Engine::on_threads. Exceptions cannot escape its worker callback.
template <class Runner>
inline MoePlan plan_moe(const WeightsView& w, int layer, const std::vector<float>& x, Runner run, bool allow_ties=false) {
    constexpr size_t embedding=2688, hidden=1856, shared=3712, n_experts=128, used=6;
    if(layer<0 || layer>=52 || w.layout().blocks[static_cast<size_t>(layer)]!=BlockKind::Moe || x.size()!=embedding)
        throw std::invalid_argument("Nemotron MoE: wrong layer or input geometry");
    for(float v:x) if(!std::isfinite(v)) throw std::invalid_argument("Nemotron MoE: nonfinite input");
    const auto p="blk."+std::to_string(layer)+".";
    auto bias=w.f32(p+"exp_probs_b.bias");
    const auto router_name=p+"ffn_gate_inp.weight";
    std::exception_ptr failure;
    std::mutex lock;
    std::vector<float> logits(n_experts);
    run(n_experts,[&](size_t e) {
        try {
            const auto row=w.row(router_name,e);
            if(row.bytes!=embedding*4) throw std::runtime_error("Nemotron MoE: bad router row");
            for(size_t j=0;j<embedding;j++) logits[e]+=read_f32_le(row.data+4*j)*x[j];
        } catch(...) { std::lock_guard<std::mutex> guard(lock); if(!failure) failure=std::current_exception(); }
    });
    if(failure) std::rethrow_exception(failure);
    const auto selected=route(logits,bias,used,2.5f,allow_ties);
    MoePlan plan{layer,&w,w.matrix(p+"ffn_up_shexp.weight"),w.matrix(p+"ffn_down_shexp.weight"),{}};
    if(plan.shared_up.bytes!=shared*(embedding/32)*34 || plan.shared_down.bytes!=embedding*(shared/32)*34)
        throw std::runtime_error("Nemotron MoE: bad shared matrix size");
    plan.experts.reserve(used);
    for(const auto& pick:selected) {
        auto up=w.matrix(p+"ffn_up_exps.weight",static_cast<int>(pick.index));
        auto down=w.matrix(p+"ffn_down_exps.weight",static_cast<int>(pick.index));
        if(up.bytes!=hidden*(embedding/32)*18 || down.bytes!=embedding*(hidden/32)*18)
            throw std::runtime_error("Nemotron MoE: bad expert matrix size");
        plan.experts.push_back({pick,up,down});
    }
    return plan;
}

// CPU reference: consume the same routing and slice plan as a future GPU path.
template <class Runner>
inline std::vector<float> stream_moe_parallel(const WeightsView& w, int layer, const std::vector<float>& x, Runner run) {
    constexpr size_t embedding=2688, hidden=1856, shared=3712;
    const auto plan=plan_moe(w,layer,x,run);
    auto parallel=[&](size_t n, const auto& body) {
        std::exception_ptr failure;
        std::mutex lock;
        run(n,[&](size_t i) {
            try { body(i); }
            catch(...) { std::lock_guard<std::mutex> guard(lock); if(!failure) failure=std::current_exception(); }
        });
        if(failure) std::rethrow_exception(failure);
    };
    // Q8_0 shared branch is independent and is not multiplied by routed scale.
    std::vector<float> mid_shared(shared), result(embedding);
    parallel(shared,[&](size_t i) {
        if(i>=shared) throw std::runtime_error("Nemotron MoE: shared row out of range");
        mid_shared[i]=q8_dot(plan.shared_up.data+i*(embedding/32)*34,x.data(),embedding);
    });
    relu_squared(mid_shared);
    parallel(embedding,[&](size_t i) {
        if(i>=embedding) throw std::runtime_error("Nemotron MoE: output row out of range");
        result[i]=q8_dot(plan.shared_down.data+i*(shared/32)*34,mid_shared.data(),shared);
    });
    // The ordinary CPU reference performs up -> ReLU² -> down for each picked
    // expert. The production engine cannot reuse its gate+SwiGLU expert path.
    std::vector<float> mid(hidden);
    for(const auto& expert:plan.experts) {
        parallel(hidden,[&](size_t i) {
            if(i>=hidden) throw std::runtime_error("Nemotron MoE: expert row out of range");
            mid[i]=q4_dot(expert.up.data+i*(embedding/32)*18,x.data(),embedding);
        });
        relu_squared(mid);
        parallel(embedding,[&](size_t i) {
            if(i>=embedding) throw std::runtime_error("Nemotron MoE: output row out of range");
            result[i]+=expert.selection.weight*q4_dot(expert.down.data+i*(hidden/32)*18,mid.data(),hidden);
        });
    }
    for(float v:result) if(!std::isfinite(v)) throw std::runtime_error("Nemotron MoE: nonfinite output");
    return result;
}
inline std::vector<float> stream_moe(const WeightsView& w, int layer, const std::vector<float>& x) {
    return stream_moe_parallel(w,layer,x,[](size_t n,const auto& fn) {
        for(size_t i=0;i<n;i++) fn(i);
    });
}
} // namespace restrata::nemotron
