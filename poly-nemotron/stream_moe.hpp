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
// Runner must call every index exactly once and join before it returns. The
// callback never throws, matching PolyStrata's Engine::on_threads contract.
// This is still scalar arithmetic, not the engine's optimized MoE kernels.
template <class Runner>
inline std::vector<float> stream_moe_parallel(const WeightsView& w, int layer, const std::vector<float>& x, Runner run) {
    constexpr size_t embedding=2688, hidden=1856, shared=3712, n_experts=128, used=6;
    if(layer<0 || layer>=52 || w.layout().blocks[static_cast<size_t>(layer)]!=BlockKind::Moe || x.size()!=embedding)
        throw std::invalid_argument("Nemotron MoE: wrong layer or input geometry");
    for(float v:x) if(!std::isfinite(v)) throw std::invalid_argument("Nemotron MoE: nonfinite input");
    const auto p="blk."+std::to_string(layer)+".";
    auto bias=w.f32(p+"exp_probs_b.bias");
    const auto router_name=p+"ffn_gate_inp.weight", shared_up=p+"ffn_up_shexp.weight",
               shared_down=p+"ffn_down_shexp.weight", expert_up=p+"ffn_up_exps.weight",
               expert_down=p+"ffn_down_exps.weight";
    auto parallel=[&](size_t n, const auto& body) {
        std::exception_ptr failure;
        std::mutex lock;
        run(n,[&](size_t i) {
            try { body(i); }
            catch(...) { std::lock_guard<std::mutex> guard(lock); if(!failure) failure=std::current_exception(); }
        });
        if(failure) std::rethrow_exception(failure);
    };
    std::vector<float> logits(n_experts);
    parallel(n_experts,[&](size_t e) {
        const auto row=w.row(router_name,e);
        if(row.bytes!=embedding*4) throw std::runtime_error("Nemotron MoE: bad router row");
        for(size_t j=0;j<embedding;j++) logits[e]+=read_f32_le(row.data+4*j)*x[j];
    });
    const auto chosen=route(logits,bias,used);
    // Q8_0 shared branch is independent and is not multiplied by routed scale.
    std::vector<float> mid_shared(shared), result(embedding);
    parallel(shared,[&](size_t i) {
        auto row=w.row(shared_up,i);
        mid_shared[i]=q8_dot(row.data,x.data(),embedding);
    });
    relu_squared(mid_shared);
    parallel(embedding,[&](size_t i) {
        auto row=w.row(shared_down,i);
        result[i]=q8_dot(row.data,mid_shared.data(),shared);
    });
    // The ordinary CPU reference performs up -> ReLU² -> down for each picked
    // expert. The production engine cannot reuse its gate+SwiGLU expert path.
    std::vector<float> mid(hidden);
    for(const auto& selection:chosen) {
        parallel(hidden,[&](size_t i) {
            auto row=w.row(expert_up,i,static_cast<int>(selection.index));
            mid[i]=q4_dot(row.data,x.data(),embedding);
        });
        relu_squared(mid);
        parallel(embedding,[&](size_t i) {
            auto row=w.row(expert_down,i,static_cast<int>(selection.index));
            result[i]+=selection.weight*q4_dot(row.data,mid.data(),hidden);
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
