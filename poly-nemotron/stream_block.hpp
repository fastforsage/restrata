// Per-block GGUF-backed CPU diagnostic, not engine dispatch or a full model.
#pragma once
#include "stream_attention.hpp"
#include "stream_mamba.hpp"
#include "stream_moe.hpp"
#include <memory>
#include <utility>

namespace restrata::nemotron {
class StreamBlock {
    const WeightsView& weights_;
    int layer_;
    BlockKind kind_;
    std::vector<float> norm_;
    std::unique_ptr<StreamAttention> attention_;
    std::unique_ptr<StreamMamba> mamba_;
    static BlockKind kind(const WeightsView& w,int layer) {
        if(layer<0 || layer>=52) throw std::invalid_argument("Nemotron block: layer out of range");
        return w.layout().blocks[static_cast<size_t>(layer)];
    }
public:
    // The WeightsView must outlive all blocks and copied snapshots.
    StreamBlock(const WeightsView& w,int layer,size_t context)
      : weights_(w), layer_(layer), kind_(kind(w,layer)),
        norm_(w.f32("blk."+std::to_string(layer)+".attn_norm.weight")) {
        if(kind_==BlockKind::Attention) attention_=std::make_unique<StreamAttention>(w,layer,context);
        if(kind_==BlockKind::Mamba) mamba_=std::make_unique<StreamMamba>(w,layer);
    }
    StreamBlock(const StreamBlock& other)
      : weights_(other.weights_), layer_(other.layer_), kind_(other.kind_), norm_(other.norm_),
        attention_(other.attention_ ? std::make_unique<StreamAttention>(*other.attention_) : nullptr),
        mamba_(other.mamba_ ? std::make_unique<StreamMamba>(*other.mamba_) : nullptr) {}
    StreamBlock& operator=(const StreamBlock&)=delete;
    void reset() { if(attention_) attention_->reset(); if(mamba_) mamba_->reset(); }
    std::vector<float> step(const std::vector<float>& x) {
        if(x.size()!=2688 || norm_.size()!=2688) throw std::invalid_argument("Nemotron block: bad input width");
        double sum=0;
        for(float v:x) { if(!std::isfinite(v)) throw std::invalid_argument("Nemotron block: nonfinite input"); sum+=double(v)*v; }
        const float inv=1.f/std::sqrt(float(sum/x.size())+1e-5f);
        std::vector<float> normalized(x.size());
        for(size_t i=0;i<x.size();i++) {
            normalized[i]=x[i]*inv*norm_[i];
            if(!std::isfinite(normalized[i])) throw std::runtime_error("Nemotron block: nonfinite norm");
        }
        // Transactional state: only commit after branch AND residual succeed.
        // This copying is a deliberately slow reference, not a production design.
        auto a=attention_ ? std::make_unique<StreamAttention>(*attention_) : nullptr;
        auto m=mamba_ ? std::make_unique<StreamMamba>(*mamba_) : nullptr;
        std::vector<float> output;
        if(a) output=a->step(normalized);
        else if(m) output=m->step(normalized);
        else output=stream_moe(weights_,layer_,normalized);
        for(size_t i=0;i<x.size();i++) {
            output[i]+=x[i];
            if(!std::isfinite(output[i])) throw std::runtime_error("Nemotron block: nonfinite residual");
        }
        if(a) attention_.swap(a);
        if(m) mamba_.swap(m);
        return output;
    }
};
} // namespace restrata::nemotron
