// Scalar reference for Nemotron-H's causal grouped-query attention, operating
// on already-projected Q/K/V. This is NOT a production GPU model backend.
// llama.cpp nemotron-h.cpp at b580dc116e822c85138c7dfcfc396ec60645cb23
// calls build_qkv -> build_attn directly; it does not apply a RoPE operator.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <limits>
#include <stdexcept>
#include <vector>

namespace restrata::nemotron {
class Attention {
    size_t heads_, kv_heads_, dim_, capacity_;
    std::vector<std::vector<float>> keys_, values_;
    static void finite(const std::vector<float>& v) {
        for (float x:v) if(!std::isfinite(x)) throw std::invalid_argument("nonfinite attention input");
    }
public:
    Attention(size_t heads, size_t kv_heads, size_t dim, size_t capacity)
      : heads_(heads), kv_heads_(kv_heads), dim_(dim), capacity_(capacity) {
        if (!heads || !kv_heads || !dim || !capacity || heads%kv_heads ||
            heads>4096 || kv_heads>4096 || dim>4096 || capacity>1048576)
            throw std::invalid_argument("bad attention geometry");
    }
    size_t position() const { return keys_.size(); }
    void reset() { keys_.clear(); values_.clear(); }
    std::vector<float> step(const std::vector<float>& q, const std::vector<float>& k, const std::vector<float>& v) {
        if(q.size()!=heads_*dim_ || k.size()!=kv_heads_*dim_ || v.size()!=kv_heads_*dim_ || position()>=capacity_)
            throw std::invalid_argument("bad attention input or full context");
        finite(q); finite(k); finite(v);
        // Transactional update: failed computations do not append partial state.
        std::vector<float> out(heads_*dim_), scores(position()+1);
        const float scale=1.f/std::sqrt(float(dim_));
        for(size_t h=0;h<heads_;++h) {
            const size_t kv=h/(heads_/kv_heads_);
            for(size_t t=0;t<scores.size();++t) {
                const auto& key = t==position() ? k : keys_[t];
                float dot=0.f;
                for(size_t d=0;d<dim_;++d) dot+=q[h*dim_+d]*key[kv*dim_+d];
                scores[t]=dot*scale;
                if(!std::isfinite(scores[t])) throw std::invalid_argument("nonfinite attention score");
            }
            const float max=*std::max_element(scores.begin(),scores.end());
            float denom=0.f;
            for(auto& score:scores) { score=std::exp(score-max); denom+=score; }
            for(size_t t=0;t<scores.size();++t) {
                const auto& value = t==position() ? v : values_[t];
                const float weight=scores[t]/denom;
                for(size_t d=0;d<dim_;++d) out[h*dim_+d]+=weight*value[kv*dim_+d];
            }
        }
        finite(out);
        keys_.push_back(k);
        try { values_.push_back(v); } catch (...) { keys_.pop_back(); throw; }
        return out;
    }
};
} // namespace restrata::nemotron
