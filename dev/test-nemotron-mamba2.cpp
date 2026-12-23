// Real Nemotron tensor geometry, synthetic weights: does not run the model.
#include "../engine-reference/mamba2.hpp"
#include <cassert>
#include <cmath>
#include <iostream>
#include <vector>
using namespace restrata::reference;
static bool near(float a, float b) { return std::abs(a-b) < 2e-4f*(1.f+std::abs(b)); }
int main() {
    Mamba2Shape s{64,64,8,128,4};
    assert(s.inner()==4096 && s.channels()==6144);
    Mamba2Weights w;
    w.conv.assign(s.channels()*s.conv_width,0.f);
    for(size_t c=0;c<s.channels();++c) w.conv[c*s.conv_width+3]=1.f;
    w.a.assign(s.heads,0.f); w.d.assign(s.heads,0.f); w.dt_bias.assign(s.heads,0.f);
    Mamba2Reference mixer(s,w);
    std::vector<float> xbc(s.channels(),0.f), dt(s.heads,0.f);
    for (size_t i=0;i<s.inner();++i) xbc[i]=1.f;
    for (size_t g=0;g<s.groups;++g) for(size_t i=0;i<s.state;++i) {
        xbc[s.inner()+g*s.state+i]=0.1f*float(g+1);
        xbc[s.inner()+s.groups*s.state+g*s.state+i]=0.2f;
    }
    auto first=mixer.step(xbc,dt);
    for(size_t g=0;g<s.groups;++g) {
        float expected=float(s.state)*std::log(2.f)*silu(1.f)*silu(0.1f*float(g+1))*silu(0.2f);
        for(size_t h=g*8;h<(g+1)*8;++h) for(size_t d=0;d<s.head_dim;++d)
            assert(near(first[h*s.head_dim+d],expected));
    }
    auto saved=mixer;
    auto second=mixer.step(xbc,dt);
    assert(second==saved.step(xbc,dt));
    for(size_t i=0;i<first.size();++i) assert(near(second[i],2.f*first[i]));
    mixer.reset(); assert(mixer.step(xbc,dt)==first);
    assert(mixer.scan_state().size()==524288);
    assert(mixer.convolution_state().size()==18432);
    std::cout << "Nemotron synthetic grouped Mamba-2 state and reset: OK\n";
}
