// Slow scalar diagnostic using validated GGUF Q8_0 attention weights.
// Input is already normalized. No RoPE per pinned Nemotron-H graph. Not a
// production cache, GPU kernel, engine adapter or inference implementation.
#pragma once
#include "weights.hpp"
#include "quant_moe.hpp"
#include "attention.hpp"
#include <stdexcept>
#include <string>
#include <vector>

namespace restrata::nemotron {
class StreamAttention {
    const WeightsView& weights_;
    std::string prefix_;
    Attention state_;
    std::vector<float> project(const char* name, const std::vector<float>& x, size_t rows) const {
        std::vector<float> out(rows);
        const std::string tensor=prefix_+name;
        for(size_t i=0;i<rows;i++) {
            auto row=weights_.row(tensor,i);
            if(row.bytes!=x.size()/32*34) throw std::runtime_error("Nemotron attention: wrong row width");
            out[i]=q8_dot(row.data,x.data(),x.size());
            if(!std::isfinite(out[i])) throw std::runtime_error("Nemotron attention: nonfinite projection");
        }
        return out;
    }
public:
    // WeightsView must outlive this object; GGUF file must remain unchanged.
    StreamAttention(const WeightsView& weights, int layer, size_t capacity)
      : weights_(weights), prefix_("blk."+std::to_string(layer)+"."), state_(32,2,128,capacity) {
        if(layer<0 || layer>=52 || weights.layout().blocks[static_cast<size_t>(layer)]!=BlockKind::Attention)
            throw std::invalid_argument("Nemotron attention: wrong layer");
    }
    size_t position() const { return state_.position(); }
    void reset() { state_.reset(); }
    std::vector<float> step(const std::vector<float>& input) {
        if(input.size()!=2688) throw std::invalid_argument("Nemotron attention: bad input width");
        for(float x:input) if(!std::isfinite(x)) throw std::invalid_argument("Nemotron attention: nonfinite input");
        auto q=project("attn_q.weight",input,4096);
        auto k=project("attn_k.weight",input,256);
        auto v=project("attn_v.weight",input,256);
        // Copy for a diagnostic transactional update, including output projection.
        // Production must use rollback/commit without copying the entire cache.
        auto next=state_;
        auto mixed=next.step(q,k,v);
        auto output=project("attn_output.weight",mixed,2688);
        state_=std::move(next);
        return output;
    }
};
} // namespace restrata::nemotron
