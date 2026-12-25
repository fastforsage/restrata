// CPU diagnostic primitives for Nemotron's Q4_0/Q8_0 MoE. NOT an inference
// backend. Packed rows follow ggml block layout, little-endian fp16 scales.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <utility>
#include <vector>

namespace restrata::nemotron {
inline float f16(std::uint8_t lo, std::uint8_t hi) {
    const unsigned x=unsigned(lo)|(unsigned(hi)<<8), exp=(x>>10)&31, mant=x&1023;
    float v;
    if (exp==0) v=std::ldexp(float(mant),-24);
    else if (exp==31) v=mant ? std::numeric_limits<float>::quiet_NaN() : std::numeric_limits<float>::infinity();
    else v=std::ldexp(float(1024+mant),int(exp)-25);
    return (x&0x8000) ? -v : v;
}
inline float q4_dot(const std::uint8_t* row, const float* x, size_t n) {
    if (!row || !x || !n || n%32) throw std::invalid_argument("Q4_0 row width must be a positive multiple of 32");
    float sum=0.f;
    for(size_t block=0;block<n/32;++block) {
        const auto* b=row+18*block; const float d=f16(b[0],b[1]);
        for(size_t j=0;j<16;++j) {
            sum += d * float(int(b[2+j]&15)-8) * x[block*32+j];
            sum += d * float(int(b[2+j]>>4)-8) * x[block*32+j+16];
        }
    }
    return sum;
}
inline float q8_dot(const std::uint8_t* row, const float* x, size_t n) {
    if (!row || !x || !n || n%32) throw std::invalid_argument("Q8_0 row width must be a positive multiple of 32");
    float sum=0.f;
    for(size_t block=0;block<n/32;++block) {
        const auto* b=row+34*block; const float d=f16(b[0],b[1]);
        for(size_t j=0;j<32;++j) {
            const int q=b[2+j]<128 ? int(b[2+j]) : int(b[2+j])-256;
            sum += d * float(q) * x[block*32+j];
        }
    }
    return sum;
}
inline std::vector<float> matvec(const std::vector<std::uint8_t>& matrix,
                                  const std::vector<float>& x, size_t rows, bool q4) {
    if (x.empty() || x.size()%32 || !rows || rows>SIZE_MAX/((x.size()/32)*(q4?18:34)))
        throw std::invalid_argument("bad quantized matrix dimensions");
    const size_t stride=(x.size()/32)*(q4?18:34);
    if(matrix.size()!=rows*stride) throw std::invalid_argument("bad quantized matrix length");
    std::vector<float> out(rows);
    for(size_t i=0;i<rows;++i) out[i]=q4 ? q4_dot(matrix.data()+i*stride,x.data(),x.size())
                                         : q8_dot(matrix.data()+i*stride,x.data(),x.size());
    return out;
}
struct Selected { size_t index; float weight; };
inline std::vector<Selected> route(const std::vector<float>& logits, const std::vector<float>& bias,
                                   size_t top_k, float scale=2.5f, bool allow_ties=false) {
    if(logits.empty() || logits.size()!=bias.size() || !top_k || top_k>logits.size() || !std::isfinite(scale) || scale<=0)
        throw std::invalid_argument("bad router geometry");
    std::vector<float> prob(logits.size()), score(logits.size());
    std::vector<size_t> order(logits.size());
    for(size_t i=0;i<logits.size();++i) {
        if(!std::isfinite(logits[i]) || !std::isfinite(bias[i])) throw std::invalid_argument("nonfinite router value");
        const float e=std::exp(-std::abs(logits[i]));
        prob[i]=logits[i]>=0 ? 1.f/(1.f+e) : e/(1.f+e);
        score[i]=prob[i]+bias[i]; order[i]=i;
        if (!std::isfinite(score[i])) throw std::invalid_argument("nonfinite router score");
    }
    // Match pinned ggml CPU's std::sort comparator when the live prototype
    // permits ties. The strict diagnostic default still rejects the boundary:
    // other ggml backends can choose different experts for equal scores.
    auto compare=[&](size_t a,size_t b){return score[a]>score[b];};
    if(allow_ties) std::sort(order.begin(),order.end(),compare);
    else std::stable_sort(order.begin(),order.end(),compare);
    if(!allow_ties && top_k<order.size() && score[order[top_k-1]]==score[order[top_k]])
        throw std::invalid_argument("ambiguous top-k boundary");
    float sum=0; for(size_t i=0;i<top_k;++i) sum+=prob[order[i]];
    sum=std::max(sum,6.103515625e-5f);
    std::vector<Selected> out;
    for(size_t i=0;i<top_k;++i) out.push_back({order[i],scale*prob[order[i]]/sum});
    return out;
}
// Hidden activation of the routed and shared branches is ReLU squared, no gate.
inline void relu_squared(std::vector<float>& x) {
    for(auto& v:x) { v=std::max(v,0.f); v*=v; }
}
// One CPU diagnostic MoE block. Router is F32, routed experts are Q4_0,
// shared expert Q8_0. All matrices use GGUF contiguous rows. No pre-norm or
// residual, and deliberately no hardware/backend dispatch.
struct Expert { std::vector<std::uint8_t> up, down; };
inline std::vector<float> moe(const std::vector<float>& input,
                              const std::vector<float>& router, const std::vector<float>& bias,
                              const std::vector<Expert>& experts, const Expert& shared,
                              size_t hidden, size_t shared_hidden, size_t top_k, float scale=2.5f) {
    const size_t n=input.size(), count=experts.size();
    if (!n || n%32 || !hidden || hidden%32 || !shared_hidden || shared_hidden%32 ||
        !count || count!=bias.size() || n>SIZE_MAX/count || router.size()!=count*n)
        throw std::invalid_argument("bad MoE shape");
    for (float x:input) if(!std::isfinite(x)) throw std::invalid_argument("nonfinite MoE input");
    std::vector<float> logits(count,0.f);
    for(size_t i=0;i<count;++i)
        for(size_t j=0;j<n;++j) logits[i]+=router[i*n+j]*input[j];
    auto chosen=route(logits,bias,top_k,scale);
    auto work=matvec(shared.up,input,shared_hidden,false);
    relu_squared(work);
    auto out=matvec(shared.down,work,n,false);
    for(const auto& c:chosen) {
        work=matvec(experts[c.index].up,input,hidden,true);
        relu_squared(work);
        auto value=matvec(experts[c.index].down,work,n,true);
        for(size_t j=0;j<n;++j) out[j]+=c.weight*value[j];
    }
    return out;
}
} // namespace restrata::nemotron
