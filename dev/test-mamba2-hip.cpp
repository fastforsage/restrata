// Opt-in GPU parity test; does not load a model or start the service.
#include "../engine-reference/mamba2.hpp"
#include "../engine-reference/mamba2_hip.hpp"
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <vector>
using namespace restrata::reference;
namespace hipref=restrata::mamba2_hip;
static void ck(hipError_t e) { if (e!=hipSuccess) { std::cerr << hipGetErrorString(e) << '\n'; std::exit(1); } }
static void same(float a,float b) {
    if (!std::isfinite(a) || !std::isfinite(b) || std::abs(a-b)>1e-4f*(1.f+std::abs(b))) {
        std::cerr << "GPU " << a << " vs CPU " << b << '\n'; std::exit(1);
    }
}
struct Device {
    float* p=nullptr; size_t n;
    explicit Device(size_t size) : n(size) { if(n) ck(hipMalloc((void**)&p,n*sizeof(float))); }
    ~Device(){if(p) hipFree(p);}
    Device(const Device&)=delete;
    void put(const std::vector<float>& v) { if(v.size()!=n) std::abort(); if(n) ck(hipMemcpy(p,v.data(),n*sizeof(float),hipMemcpyHostToDevice)); }
    std::vector<float> get() const { std::vector<float> v(n); if(n) ck(hipMemcpy(v.data(),p,n*sizeof(float),hipMemcpyDeviceToHost)); return v; }
};
static void run(Mamba2Shape s) {
    const size_t I=s.inner(), CH=s.channels();
    Mamba2Weights w;
    for(size_t i=0;i<CH*s.conv_width;i++) w.conv.push_back(float(int(i%13)-6)*0.05f);
    for(size_t i=0;i<CH;i++) w.conv_bias.push_back(float(int(i%7)-3)*0.03f);
    for(size_t h=0;h<s.heads;h++) { w.a.push_back(-0.05f*(h%7+1)); w.d.push_back(0.02f*(h%5)); w.dt_bias.push_back(float(int(h%5)-2)*0.03f); }
    std::vector<float> norm(I); for(size_t i=0;i<I;i++) norm[i]=0.5f+0.01f*(i%19);
    Device conv(w.conv.size()), cb(CH), bias(s.heads), a(s.heads), d(s.heads), nw(I),
           history(CH*(s.conv_width-1)), state(I*s.state), inp(CH), z(I), dt(s.heads), tmp(CH), y(I), out(I);
    conv.put(w.conv); cb.put(w.conv_bias); bias.put(w.dt_bias); a.put(w.a); d.put(w.d); nw.put(norm);
    history.put(std::vector<float>(history.n,0)); state.put(std::vector<float>(state.n,0));
    Mamba2Reference cpu(s,w);
    for(int t=0;t<7;t++) {
        std::vector<float> iv(CH),zv(I),tv(s.heads);
        for(size_t i=0;i<CH;i++) iv[i]=float(int((i*7+t*11)%23)-11)*0.09f;
        for(size_t i=0;i<I;i++) zv[i]=float(int((i*3+t*5)%17)-8)*0.14f;
        for(size_t i=0;i<s.heads;i++) tv[i]=float(int((i+t)%9)-4)*0.15f;
        inp.put(iv); z.put(zv); dt.put(tv);
        hipref::Shape hs{int(s.heads),int(s.head_dim),int(s.groups),int(s.state),int(s.conv_width)};
        ck(hipref::step(hs,inp.p,z.p,dt.p,conv.p,cb.p,bias.p,a.p,d.p,nw.p,1e-5f,
                        history.p,state.p,tmp.p,y.p,out.p,nullptr));
        ck(hipDeviceSynchronize());
        auto expected=gated_rms(cpu.step(iv,tv),zv,norm,s.groups,1e-5f), actual=out.get();
        for(size_t i=0;i<I;i++) same(actual[i],expected[i]);
        auto hs0=history.get(), ss0=state.get();
        for(size_t i=0;i<hs0.size();i++) same(hs0[i],cpu.convolution_state()[i]);
        for(size_t i=0;i<ss0.size();i++) same(ss0[i],cpu.scan_state()[i]);
    }
}
int main() {
    run({4,2,2,3,4}); run({4,3,1,5,1}); run({128,64,1,128,4});
    // Nemotron Lightning's 64 heads, eight groups and 128-value states.
    run({64,64,8,128,4});
    std::cout << "Mamba-2 HIP synthetic output and states match scalar reference\n";
}
