#include "../engine-reference/mamba2.hpp"
#include <cassert>
#include <cmath>
#include <iostream>
using namespace restrata::reference;
static bool near(float a, float b) { return std::abs(a-b) < 1e-5f*(1+std::abs(b)); }
int main() {
    Mamba2Shape s{2,1,2,1,2};
    Mamba2Weights w;
    w.conv.resize(s.channels()*s.conv_width);
    for (size_t i=0; i<s.channels(); ++i) { w.conv[2*i]=0.5f; w.conv[2*i+1]=1.f; }
    w.a={-1.f, -2.f}; w.d={0.1f,0.2f}; w.dt_bias={0.f,0.f};
    Mamba2Reference m(s,w);
    std::vector<float> x{1,2,3,4,5,6}, dt{0,0};
    const float delta=std::log(2.f);
    auto y=m.step(x,dt);
    assert(near(y[0],delta*silu(1)*silu(3)*silu(5)+0.1f*silu(1)));
    assert(near(y[1],delta*silu(2)*silu(4)*silu(6)+0.2f*silu(2)));
    auto state=m.scan_state();
    auto y2=m.step(x,dt);
    assert(near(m.scan_state()[0],state[0]*0.5f+delta*silu(1.5f)*silu(4.5f)));
    assert(near(m.scan_state()[1],state[1]*0.25f+delta*silu(3)*silu(6)));
    assert(near(y2[0],m.scan_state()[0]*silu(7.5f)+0.1f*silu(1.5f)));
    auto snapshot=m; // independent per-sequence state / branch
    auto expected=m.step(x,dt);
    assert(snapshot.step(x,dt)==expected);
    snapshot.reset();
    assert(snapshot.step(x,dt)==y);
    auto before=m.scan_state(), before_conv=m.convolution_state();
    try { m.step({1},{0}); assert(false); } catch (const std::invalid_argument&) {}
    assert(before==m.scan_state() && before_conv==m.convolution_state());
    try { Mamba2Reference bad({3,1,2,1,1},w); assert(false); } catch (const std::invalid_argument&) {}
    auto norm=gated_rms({2,4,6,8},{1,1,1,1},{1,2,3,4},2,0.00001f);
    float g=silu(1.f);
    assert(near(norm[0],2.f*g/std::sqrt(10.f*g*g+0.00001f)));
    assert(near(norm[2],18.f*g/std::sqrt(50.f*g*g+0.00001f)));
    try { gated_rms({1,2},{1,2},{1,1},3,1e-5f); assert(false); } catch (const std::invalid_argument&) {}
    // Exact Granite geometry: tests sizing and recurrence without model weights.
    Mamba2Shape granite{128,64,1,128,4};
    Mamba2Weights gw;
    gw.conv.assign(granite.channels()*granite.conv_width, 0.f);
    gw.a.assign(granite.heads,-1.f); gw.d.assign(granite.heads,1.f); gw.dt_bias.assign(granite.heads,0.f);
    Mamba2Reference gm(granite,gw);
    auto zero=gm.step(std::vector<float>(granite.channels(),1.f),std::vector<float>(granite.heads,0.f));
    assert(zero.size()==8192 && gm.scan_state().size()==1048576 && gm.convolution_state().size()==25344);
    for (float v:zero) assert(v==0.f);
    assert(std::isfinite(softplus(1000.f)) && softplus(1000.f)==1000.f);
    assert(std::isfinite(silu(-1000.f)));
    std::cout << "Mamba2 scalar reference checks passed\n";
}
