// Slow, bounded CPU diagnostic for one *validated* Nemotron MoE block.
// Directly reads quantized rows from GGUF views. No batching, pre-norm,
// residual, threading, GPU, engine integration, or full-model inference.
#pragma once
#include "weights.hpp"
#include "quant_moe.hpp"
#include <cmath>
#include <cstring>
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
inline std::vector<float> stream_moe(const WeightsView& w, int layer, const std::vector<float>& x) {
    constexpr size_t embedding=2688, hidden=1856, shared=3712, n_experts=128, used=6;
    if(layer<0 || layer>=52 || w.layout().blocks[static_cast<size_t>(layer)]!=BlockKind::Moe || x.size()!=embedding)
        throw std::invalid_argument("Nemotron MoE: wrong layer or input geometry");
    for(float v:x) if(!std::isfinite(v)) throw std::invalid_argument("Nemotron MoE: nonfinite input");
    const auto p="blk."+std::to_string(layer)+".";
    auto bias=w.f32(p+"exp_probs_b.bias");
    std::vector<float> logits(n_experts);
    for(size_t e=0;e<n_experts;e++) {
        const auto row=w.row(p+"ffn_gate_inp.weight",e);
        if(row.bytes!=embedding*4) throw std::runtime_error("Nemotron MoE: bad router row");
        for(size_t j=0;j<embedding;j++) logits[e]+=read_f32_le(row.data+4*j)*x[j];
    }
    const auto chosen=route(logits,bias,used);
    // Q8_0 shared branch is independent and is not multiplied by routed scale.
    std::vector<float> mid_shared(shared), result(embedding);
    for(size_t i=0;i<shared;i++) {
        auto row=w.row(p+"ffn_up_shexp.weight",i);
        mid_shared[i]=q8_dot(row.data,x.data(),embedding);
    }
    relu_squared(mid_shared);
    for(size_t i=0;i<embedding;i++) {
        auto row=w.row(p+"ffn_down_shexp.weight",i);
        result[i]=q8_dot(row.data,mid_shared.data(),shared);
    }
    // The ordinary CPU reference performs up -> ReLU² -> down for each picked
    // expert. The production engine cannot reuse its gate+SwiGLU expert path.
    std::vector<float> mid(hidden);
    for(const auto& selection:chosen) {
        for(size_t i=0;i<hidden;i++) {
            auto row=w.row(p+"ffn_up_exps.weight",i,static_cast<int>(selection.index));
            mid[i]=q4_dot(row.data,x.data(),embedding);
        }
        relu_squared(mid);
        for(size_t i=0;i<embedding;i++) {
            auto row=w.row(p+"ffn_down_exps.weight",i,static_cast<int>(selection.index));
            result[i]+=selection.weight*q4_dot(row.data,mid.data(),hidden);
        }
    }
    for(float v:result) if(!std::isfinite(v)) throw std::runtime_error("Nemotron MoE: nonfinite output");
    return result;
}
} // namespace restrata::nemotron
