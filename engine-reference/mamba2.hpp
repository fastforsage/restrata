// Scalar CPU reference for Mamba-2 convolution and selective scan only.
// This is NOT a model backend; no production request may dispatch here.
// Layout and equations follow the pinned PolyStrata strata-llama mamba-base.cpp
// and ggml-cpu ops.cpp (ggml_compute_forward_ssm_scan_f32).
#pragma once
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <stdexcept>
#include <utility>
#include <vector>

namespace restrata::reference {
struct Mamba2Shape {
    std::size_t heads, head_dim, groups, state, conv_width;
    std::size_t inner() const { return heads * head_dim; }
    std::size_t channels() const { return inner() + 2 * groups * state; }
    void validate() const {
        if (!heads || !head_dim || !groups || !state || !conv_width || heads % groups)
            throw std::invalid_argument("invalid Mamba2 shape");
        // Keep this debug oracle bounded and guard size computations.
        if (heads > 4096 || head_dim > 4096 || groups > 4096 || state > 4096 || conv_width > 4096 ||
            inner() > 1048576 || channels() > 2097152 || inner() * state > 16777216 ||
            channels() * conv_width > 16777216)
            throw std::invalid_argument("Mamba2 shape too large for reference");
    }
};

inline float softplus(float x) {
    return x > 20.f ? x : std::log1p(std::exp(x));
}
inline float silu(float x) { return x >= 0 ? x / (1.f + std::exp(-x)) : x * std::exp(x) / (1.f + std::exp(x)); }


// Gate precedes grouped RMS norm in the pinned Granite graph. This helper
// covers one token; scale has one element per inner channel.
inline std::vector<float> gated_rms(const std::vector<float>& y, const std::vector<float>& z,
                                    const std::vector<float>& scale, std::size_t groups, float eps) {
    if (y.empty() || y.size()!=z.size() || y.size()!=scale.size() || !groups || y.size()%groups ||
        !std::isfinite(eps) || eps<=0.f) throw std::invalid_argument("invalid gated RMS inputs");
    const std::size_t width=y.size()/groups;
    std::vector<float> out(y.size());
    for (std::size_t g=0; g<groups; ++g) {
        double square_sum=0;
        for (std::size_t i=g*width; i<(g+1)*width; ++i) {
            out[i]=silu(z[i])*y[i];
            square_sum+=double(out[i])*out[i];
        }
        const float inv=1.f/std::sqrt(float(square_sum/width)+eps);
        for (std::size_t i=g*width; i<(g+1)*width; ++i) out[i]*=inv*scale[i];
    }
    return out;
}

struct Mamba2Weights {
    // conv[channel][oldest .. newest], optional bias; A/D/dt_bias[head].
    std::vector<float> conv, conv_bias, a, d, dt_bias;
};

class Mamba2Reference {
    Mamba2Shape shape_;
    Mamba2Weights weights_;
    std::vector<float> conv_state_; // [channel][oldest .. newest], width - 1
    std::vector<float> ssm_state_;  // [head][head_dim][state]
public:
    Mamba2Reference(Mamba2Shape s, Mamba2Weights w) : shape_(s), weights_(std::move(w)) {
        s.validate();
        if (weights_.conv.size() != s.channels()*s.conv_width ||
            (!weights_.conv_bias.empty() && weights_.conv_bias.size() != s.channels()) ||
            weights_.a.size() != s.heads || weights_.d.size() != s.heads || weights_.dt_bias.size() != s.heads)
            throw std::invalid_argument("invalid Mamba2 weights");
        conv_state_.assign(s.channels()*(s.conv_width-1), 0.f);
        ssm_state_.assign(s.inner()*s.state, 0.f);
    }
    void reset() { std::fill(conv_state_.begin(),conv_state_.end(),0.f); std::fill(ssm_state_.begin(),ssm_state_.end(),0.f); }
    const std::vector<float>& convolution_state() const { return conv_state_; }
    const std::vector<float>& scan_state() const { return ssm_state_; }
    // xbc is the projected (x, B, C), dt is the raw projected time step.
    // Returns scan + D*x, before z gating, grouped RMS norm and out projection.
    std::vector<float> step(const std::vector<float>& xbc, const std::vector<float>& dt) {
        const auto s = shape_;
        if (xbc.size()!=s.channels() || dt.size()!=s.heads) throw std::invalid_argument("invalid Mamba2 input");
        std::vector<float> v(s.channels()), out(s.inner());
        const std::size_t history = s.conv_width-1;
        for (std::size_t ch=0; ch<s.channels(); ++ch) {
            float sum = weights_.conv_bias.empty() ? 0.f : weights_.conv_bias[ch];
            for (std::size_t k=0; k<history; ++k) sum += conv_state_[ch*history+k] * weights_.conv[ch*s.conv_width+k];
            sum += xbc[ch] * weights_.conv[ch*s.conv_width+history];
            for (std::size_t k=1; k<history; ++k) conv_state_[ch*history+k-1] = conv_state_[ch*history+k];
            if (history) conv_state_[ch*history+history-1] = xbc[ch];
            v[ch] = silu(sum);
        }
        for (std::size_t h=0; h<s.heads; ++h) {
            const float delta=softplus(dt[h]+weights_.dt_bias[h]);
            const float decay=std::exp(delta*weights_.a[h]);
            const std::size_t group=h/(s.heads/s.groups);
            for (std::size_t p=0; p<s.head_dim; ++p) {
                const std::size_t x=h*s.head_dim+p;
                float y=weights_.d[h]*v[x];
                for (std::size_t n=0; n<s.state; ++n) {
                    auto& state=ssm_state_[x*s.state+n];
                    state = state*decay + delta*v[x]*v[s.inner()+group*s.state+n];
                    y += state*v[s.inner()+s.groups*s.state+group*s.state+n];
                }
                out[x]=y;
            }
        }
        return out;
    }
};
} // namespace restrata::reference
