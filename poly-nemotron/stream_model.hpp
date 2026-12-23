// Full-trunk CPU diagnostic only. This is not a production model backend.
// Quantized rows use scalar float activations and can differ from ggml's
// internal activation quantization. No tokenizer, sampler, tools or GPU.
#pragma once
#include "stream_block.hpp"
#include <cmath>
#include <cstdint>
#include <memory>
#include <functional>
#include <stdexcept>
#include <vector>

namespace restrata::nemotron {
class StreamModel {
    const WeightsView& weights_;
    size_t capacity_, position_=0;
    std::vector<std::unique_ptr<StreamBlock>> blocks_;
    std::vector<float> output_norm_;
    static std::vector<float> embedding(const WeightsView& weights, int token) {
        if(token<0 || token>=131072) throw std::invalid_argument("Nemotron model: invalid token");
        auto row=weights.row("token_embd.weight",static_cast<size_t>(token));
        if(row.bytes!=2688/32*34) throw std::runtime_error("Nemotron model: wrong embedding width");
        std::vector<float> out(2688);
        for(size_t b=0;b<out.size()/32;b++) {
            const auto* q=row.data+b*34;
            const float scale=f16(q[0],q[1]);
            if(!std::isfinite(scale)) throw std::runtime_error("Nemotron model: nonfinite embedding scale");
            for(size_t j=0;j<32;j++) {
                int value=q[2+j]<128 ? int(q[2+j]) : int(q[2+j])-256;
                out[b*32+j]=scale*float(value);
            }
        }
        return out;
    }
public:
    // The WeightsView and its mapped, unmodified file outlive this object and
    // any copies. Copying duplicates ~48 MiB of recurrent state plus KV data.
    StreamModel(const WeightsView& w,size_t capacity)
      : weights_(w), capacity_(capacity), output_norm_(w.f32("output_norm.weight")) {
        if(!capacity || capacity>1048576) throw std::invalid_argument("Nemotron model: bad capacity");
        blocks_.reserve(52);
        for(int i=0;i<52;i++) blocks_.push_back(std::make_unique<StreamBlock>(w,i,capacity));
    }
    StreamModel(const StreamModel& other)
      : weights_(other.weights_), capacity_(other.capacity_), position_(other.position_), output_norm_(other.output_norm_) {
        blocks_.reserve(other.blocks_.size());
        for(const auto& b:other.blocks_) blocks_.push_back(std::make_unique<StreamBlock>(*b));
    }
    StreamModel& operator=(const StreamModel&)=delete;
    size_t position() const { return position_; }
    void reset() { for(auto& b:blocks_) b->reset(); position_=0; }
    // Computes the requested vocabulary logits in the provided order. This is
    // explicitly not a sampler or a shortcut for full logits; callers need
    // all vocabulary rows for exact greedy/top-p generation. Empty is invalid.
    using Trace = std::function<void(size_t,const std::vector<float>&)>;
    using OutputTransform = std::function<void(std::vector<float>&)>;
    std::vector<float> step(int token,const std::vector<int>& requested_logits, const Trace& trace = {},
                            const OutputTransform& transform = {}) {
        if(position_>=capacity_ || requested_logits.empty())
            throw std::invalid_argument("Nemotron model: full context or empty logit request");
        for(int id:requested_logits) if(id<0 || id>=131072)
            throw std::invalid_argument("Nemotron model: invalid logit row");
        auto hidden=embedding(weights_,token);
        std::vector<std::unique_ptr<StreamBlock>> next;
        next.reserve(blocks_.size());
        for(const auto& b:blocks_) next.push_back(std::make_unique<StreamBlock>(*b));
        for(size_t i=0;i<next.size();++i) {
            hidden=next[i]->step(hidden);
            if(trace) trace(i,hidden);
        }
        double sum=0; for(float v:hidden) sum+=double(v)*v;
        const float inv=1.f/std::sqrt(float(sum/hidden.size())+1e-5f);
        for(size_t i=0;i<hidden.size();i++) {
            hidden[i]*=inv*output_norm_[i];
            if(!std::isfinite(hidden[i])) throw std::runtime_error("Nemotron model: nonfinite output norm");
        }
        if(transform) transform(hidden);
        std::vector<float> logits; logits.reserve(requested_logits.size());
        for(int id:requested_logits) {
            auto row=weights_.row("output.weight",static_cast<size_t>(id));
            if(row.bytes!=2688/32*34) throw std::runtime_error("Nemotron model: bad output width");
            const float value=q8_dot(row.data,hidden.data(),hidden.size());
            if(!std::isfinite(value)) throw std::runtime_error("Nemotron model: nonfinite logits");
            logits.push_back(value);
        }
        // Commit all layers together only when logits succeeded. Slow copy is
        // for diagnostics and is unsuitable for the production engine.
        blocks_.swap(next); ++position_;
        return logits;
    }
};
} // namespace restrata::nemotron
