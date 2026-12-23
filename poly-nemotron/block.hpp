// Diagnostic one-block CPU composition, NOT an engine, GGUF loader, or GPU path.
// Shapes are deliberately generic so tiny synthetic networks can test control
// flow. Production geometry/quant support must be verified separately.
#pragma once
#include "attention.hpp"
#include "quant_moe.hpp"
#include "../engine-reference/mamba2.hpp"
#include <cmath>
#include <stdexcept>
#include <type_traits>
#include <utility>
#include <variant>
#include <vector>

namespace restrata::nemotron {
struct AttentionBlock {
    Attention state;
    size_t heads, kv_heads, head_dim;
    std::vector<std::uint8_t> q, k, v, out; // Q8_0, GGUF row order
};
struct MoeBlock {
    std::vector<float> router, bias;
    std::vector<Expert> experts;
    Expert shared;
    size_t hidden, shared_hidden, used;
    float scale=2.5f;
};
using Branch = std::variant<restrata::reference::Mamba2MixerReference, AttentionBlock, MoeBlock>;

class Block {
    std::vector<float> norm_;
    float epsilon_;
    Branch branch_;
public:
    Block(std::vector<float> norm, float epsilon, Branch branch)
      : norm_(std::move(norm)), epsilon_(epsilon), branch_(std::move(branch)) {
        if(norm_.empty() || !std::isfinite(epsilon_) || epsilon_<=0)
            throw std::invalid_argument("bad block norm");
        for(float x:norm_) if(!std::isfinite(x)) throw std::invalid_argument("nonfinite block norm");
    }
    void reset() {
        if(auto* m=std::get_if<restrata::reference::Mamba2MixerReference>(&branch_)) m->reset();
        if(auto* a=std::get_if<AttentionBlock>(&branch_)) a->state.reset();
    }
    std::vector<float> step(const std::vector<float>& x) {
        if(x.size()!=norm_.size()) throw std::invalid_argument("bad block input size");
        double sum=0;
        for(float v:x) { if(!std::isfinite(v)) throw std::invalid_argument("nonfinite block input"); sum+=double(v)*v; }
        const float inv=1.f/std::sqrt(float(sum/x.size())+epsilon_);
        std::vector<float> normalized(x.size());
        for(size_t i=0;i<x.size();i++) normalized[i]=x[i]*inv*norm_[i];
        // This is a diagnostic reference: copy the branch so failed steps do
        // not corrupt recurrent/KV state. Do not use this copying in production.
        Branch next=branch_;
        auto y=std::visit([&](auto& b)->std::vector<float> {
            using T=std::decay_t<decltype(b)>;
            if constexpr(std::is_same_v<T,restrata::reference::Mamba2MixerReference>) {
                return b.step(normalized);
            } else if constexpr(std::is_same_v<T,AttentionBlock>) {
                auto q=matvec(b.q,normalized,b.heads*b.head_dim,false);
                auto k=matvec(b.k,normalized,b.kv_heads*b.head_dim,false);
                auto v=matvec(b.v,normalized,b.kv_heads*b.head_dim,false);
                return matvec(b.out,b.state.step(q,k,v),x.size(),false);
            } else {
                return moe(normalized,b.router,b.bias,b.experts,b.shared,b.hidden,b.shared_hidden,b.used,b.scale);
            }
        },next);
        if(y.size()!=x.size()) throw std::invalid_argument("bad branch output size");
        for(size_t i=0;i<x.size();i++) {
            y[i]+=x[i];
            if(!std::isfinite(y[i])) throw std::invalid_argument("nonfinite block output");
        }
        branch_=std::move(next);
        return y;
    }
};
} // namespace restrata::nemotron
