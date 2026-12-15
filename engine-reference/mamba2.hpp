// Scalar CPU reference for the Granite-style Mamba-2 mixer layer.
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

// Dense F32 reference for the full mixer (no pre-norm, residual, MoE or attention).
// Matrix layout is GGML: each output row stores its input elements contiguously.
class Mamba2MixerReference {
    Mamba2Shape shape_;
    std::size_t embedding_;
    float epsilon_;
    Mamba2Reference scan_;
    std::vector<float> in_, out_, norm_;
    static std::vector<float> matvec(const std::vector<float>& matrix, const std::vector<float>& x, std::size_t rows) {
        std::vector<float> result(rows,0.f);
        for (std::size_t i=0; i<rows; ++i)
            for (std::size_t j=0; j<x.size(); ++j) result[i]+=matrix[i*x.size()+j]*x[j];
        return result;
    }
public:
    Mamba2MixerReference(Mamba2Shape shape, std::size_t embedding, float epsilon, Mamba2Weights weights,
                         std::vector<float> in, std::vector<float> out, std::vector<float> norm)
        : shape_(shape), embedding_(embedding), epsilon_(epsilon), scan_(shape,std::move(weights)),
          in_(std::move(in)), out_(std::move(out)), norm_(std::move(norm)) {
        const auto proj=shape_.inner()+shape_.channels()+shape_.heads;
        if (!embedding_ || embedding_ > 4096 || !std::isfinite(epsilon_) || epsilon_<=0 ||
            in_.size()!=embedding_*proj || out_.size()!=embedding_*shape_.inner() || norm_.size()!=shape_.inner())
            throw std::invalid_argument("invalid Mamba2 mixer weights");
    }
    void reset() { scan_.reset(); }
    const Mamba2Reference& scan() const { return scan_; }
    std::vector<float> step(const std::vector<float>& input) {
        if (input.size()!=embedding_) throw std::invalid_argument("invalid Mamba2 mixer input");
        auto proj=matvec(in_,input,shape_.inner()+shape_.channels()+shape_.heads);
        auto z_end=proj.begin()+shape_.inner(), xbc_end=z_end+shape_.channels();
        std::vector<float> z(proj.begin(),z_end), xbc(z_end,xbc_end), dt(xbc_end,proj.end());
        auto y=scan_.step(xbc,dt);
        return matvec(out_,gated_rms(y,z,norm_,shape_.groups,epsilon_),embedding_);
    }
};
} // namespace restrata::reference
