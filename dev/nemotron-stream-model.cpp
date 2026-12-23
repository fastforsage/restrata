#include "../poly-nemotron/stream_model.hpp"
#include <cassert>
#include <cmath>
#include <iostream>
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    using namespace restrata::nemotron;
    WeightsView w(argv[1]); StreamModel model(w,2);
    auto logits=model.step(0,{7,8,7});
    auto norm0=[](float a) { return a/std::sqrt((a*a+1.f)/2688.f+1e-5f); };
    auto silu=[](float a) { return a/(1.f+std::exp(-a)); };
    const float m=silu(norm0(1.f))*silu(norm0(1.f));
    float h=1.f+m/std::sqrt(m*m/512.f+1e-5f);
    const float f=norm0(h); h+=f*f; // shared MoE ReLU²
    h+=norm0(h); // first token's attention
    const float inv=1.f/std::sqrt((h*h+1.f)/2688.f+1e-5f);
    assert(std::abs(logits[0]-h*inv)<1e-4f && std::abs(logits[1]-inv)<1e-6f && logits[2]==logits[0]);
    assert(model.position()==1);
    StreamModel snapshot(model);
    try { (void)model.step(131072,{7}); assert(false); } catch(const std::invalid_argument&) {}
    try { (void)model.step(0,{131072}); assert(false); } catch(const std::invalid_argument&) {}
    assert(model.position()==1);
    try {
        (void)model.step(1,{7},[](size_t layer,const std::vector<float>&) {
            if(layer==2) throw std::runtime_error("trace cancelled");
        });
        assert(false);
    } catch(const std::runtime_error&) {}
    assert(model.position()==1);
    // The invalid output row fails only after the complete second token; its
    // Mamba and attention changes must not contaminate the next valid step.
    try { (void)model.step(1,{9}); assert(false); } catch(const std::runtime_error&) {}
    assert(model.position()==1);
    assert(model.step(0,{7,8,7})==logits);
    assert(snapshot.step(0,{7,8,7})==logits);
    assert(model.position()==2);
    try { (void)model.step(0,{7}); assert(false); } catch(const std::invalid_argument&) {}
    model.reset(); assert(model.position()==0);
    assert(model.step(0,{7,8,7})==logits);
    std::cout<<"Synthetic full-trunk CPU forward and selected logits: OK\n";
}
