// Diagnostic scalar Mamba2 over validated GGUF views; not an engine backend.
#pragma once
#include "weights.hpp"
#include "quant_moe.hpp"
#include "../engine-reference/mamba2.hpp"
#include <cmath>
#include <stdexcept>
#include <string>
#include <vector>

namespace restrata::nemotron {
class StreamMamba {
    const WeightsView& weights_;
    std::string prefix_;
    restrata::reference::Mamba2Reference scan_;
    std::vector<float> norm_;
    static restrata::reference::Mamba2Weights load(const WeightsView& w, const std::string& p) {
        restrata::reference::Mamba2Weights x;
        x.conv=w.f32(p+"ssm_conv1d.weight"); x.conv_bias=w.f32(p+"ssm_conv1d.bias");
        x.a=w.f32(p+"ssm_a"); x.d=w.f32(p+"ssm_d"); x.dt_bias=w.f32(p+"ssm_dt.bias");
        return x;
    }
    std::vector<float> project(const char* name,const std::vector<float>& x,size_t rows) const {
        std::vector<float> y(rows); const std::string tensor=prefix_+name;
        for(size_t i=0;i<rows;i++) {
            auto row=weights_.row(tensor,i);
            if(row.bytes!=x.size()/32*34) throw std::runtime_error("Nemotron Mamba: wrong row width");
            y[i]=q8_dot(row.data,x.data(),x.size());
            if(!std::isfinite(y[i])) throw std::runtime_error("Nemotron Mamba: nonfinite projection");
        }
        return y;
    }
    static std::string checked_prefix(const WeightsView& w,int layer) {
        if(layer<0 || layer>=52 || w.layout().blocks[static_cast<size_t>(layer)]!=BlockKind::Mamba)
            throw std::invalid_argument("Nemotron Mamba: wrong layer");
        return "blk."+std::to_string(layer)+".";
    }
public:
    // WeightsView outlives this object; mapped GGUF must remain unchanged.
    StreamMamba(const WeightsView& w,int layer)
      : weights_(w), prefix_(checked_prefix(w,layer)),
        scan_({64,64,8,128,4},load(w,prefix_)), norm_(w.f32(prefix_+"ssm_norm.weight")) {}
    void reset() { scan_.reset(); }
    std::vector<float> step(const std::vector<float>& input) {
        if(input.size()!=2688) throw std::invalid_argument("Nemotron Mamba: bad input width");
        for(float x:input) if(!std::isfinite(x)) throw std::invalid_argument("Nemotron Mamba: nonfinite input");
        auto proj=project("ssm_in.weight",input,10304);
        std::vector<float> z(proj.begin(),proj.begin()+4096);
        std::vector<float> xbc(proj.begin()+4096,proj.begin()+10240);
        std::vector<float> dt(proj.begin()+10240,proj.end());
        auto next=scan_;
        auto y=next.step(xbc,dt);
        for(float value:next.convolution_state()) if(!std::isfinite(value)) throw std::runtime_error("Nemotron Mamba: nonfinite convolution state");
        for(float value:next.scan_state()) if(!std::isfinite(value)) throw std::runtime_error("Nemotron Mamba: nonfinite scan state");
        auto normalized=restrata::reference::gated_rms(y,z,norm_,8,1e-5f);
        auto result=project("ssm_out.weight",normalized,2688);
        scan_=std::move(next);
        return result;
    }
};
} // namespace restrata::nemotron
