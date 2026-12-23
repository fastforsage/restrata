#include "../poly-nemotron/block.hpp"
#include <cassert>
#include <cmath>
#include <iostream>
#include <vector>
using namespace restrata::nemotron;
using namespace restrata::reference;
static std::vector<std::uint8_t> identity(size_t n) {
    std::vector<std::uint8_t> m(n*(n/32)*34,0);
    for(size_t r=0;r<n;r++) for(size_t b=0;b<n/32;b++) {
        auto p=r*(n/32)*34+b*34; m[p]=0; m[p+1]=0x3c;
        if(r/32==b) m[p+2+r%32]=1;
    }
    return m;
}
int main() {
    constexpr size_t n=32;
    const auto id=identity(n); const std::vector<float> norm(n,1.f);
    std::vector<float> x(n,1.f);
    AttentionBlock att{Attention(1,1,n,4),1,1,n,id,id,id,id};
    Block a(norm,1e-5f,att);
    auto y=a.step(x);
    float a_norm=1.f/std::sqrt(1.f+1e-5f);
    for(float v:y) assert(std::abs(v-(1.f+a_norm))<1e-5f); // residual exactly once
    auto snapshot=a; auto x2=std::vector<float>(n,2.f);
    assert(a.step(x2)==snapshot.step(x2));
    a.reset(); assert(a.step(x)==y);
    try { a.step({1}); assert(false); } catch(const std::invalid_argument&) {}
    // A zero expert/shared matrix must leave just the residual.
    auto q4=[](size_t rows,size_t cols){std::vector<std::uint8_t> w(rows*(cols/32)*18,0x88); for(size_t i=0;i<w.size();i+=18) {w[i]=0;w[i+1]=0x3c;} return w;};
    auto q8=[](size_t rows,size_t cols){std::vector<std::uint8_t> w(rows*(cols/32)*34,0); for(size_t i=0;i<w.size();i+=34) {w[i]=0;w[i+1]=0x3c;} return w;};
    Expert e{q4(n,n),q4(n,n)}, sh{q8(n,n),q8(n,n)};
    MoeBlock mb{std::vector<float>(n,0.f),{0.f},{e},sh,n,n,1,2.5f};
    Block b(norm,1e-5f,mb); assert(b.step(x)==x);
    // Zero-valued Mamba weights also leave only the residual and permit reset.
    Mamba2Shape shape{2,1,1,1,2}; Mamba2Weights w;
    w.conv.assign(shape.channels()*shape.conv_width,0.f); w.a.assign(2,-1.f); w.d.assign(2,0.f); w.dt_bias.assign(2,0.f);
    auto proj=shape.inner()+shape.channels()+shape.heads;
    Mamba2MixerReference m(shape,n,1e-5f,w,std::vector<float>(n*proj),std::vector<float>(n*shape.inner()),std::vector<float>(shape.inner(),1.f));
    Block c(norm,1e-5f,m); assert(c.step(x)==x); c.reset(); assert(c.step(x)==x);
    std::cout << "Nemotron synthetic block dispatch, RMS and residual: OK\n";
}
