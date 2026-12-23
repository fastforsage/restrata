// Opt-in synthetic GPU test; no model or service. Compiled in the image only.
#include "../engine-reference/nemotron_moe_hip.hpp"
#include "../poly-nemotron/quant_moe.hpp"
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <vector>
namespace nh=restrata::nemotron_hip;
static void check(hipError_t e) { if(e!=hipSuccess) { std::cerr<<hipGetErrorString(e)<<'\n'; std::exit(1); } }
struct Device {
    void* p=nullptr;
    explicit Device(size_t n) { check(hipMalloc(&p,n)); }
    ~Device() { if(p) hipFree(p); }
    Device(const Device&)=delete;
    Device& operator=(const Device&)=delete;
};
static void run(int rows,int cols,bool q4) {
    const size_t block=q4?18:34, stride=size_t(cols/32)*block;
    std::vector<std::uint8_t> weights(rows*stride);
    std::vector<float> input(cols),out(rows);
    for(int i=0;i<cols;++i) input[i]=std::sin(float(i)*0.037f)*0.2f;
    for(int row=0;row<rows;++row) for(int k=0;k<cols/32;++k) {
        auto* b=weights.data()+size_t(row)*stride+size_t(k)*block;
        b[0]=0; b[1]=0x28; // fp16 0.03125
        for(size_t j=2;j<block;++j) b[j]=std::uint8_t((row*7+k*13+j*3)&255);
    }
    Device dw(weights.size()), dx(input.size()*sizeof(float)), dy(out.size()*sizeof(float));
    check(hipMemcpy(dw.p,weights.data(),weights.size(),hipMemcpyHostToDevice));
    check(hipMemcpy(dx.p,input.data(),input.size()*sizeof(float),hipMemcpyHostToDevice));
    for(bool relu2 : {false,true}) {
        check(nh::matvec(static_cast<std::uint8_t*>(dw.p),static_cast<float*>(dx.p),
                         static_cast<float*>(dy.p),rows,cols,q4,relu2,nullptr));
        check(hipDeviceSynchronize());
        check(hipMemcpy(out.data(),dy.p,out.size()*sizeof(float),hipMemcpyDeviceToHost));
        for(int row=0;row<rows;++row) {
            auto* p=weights.data()+size_t(row)*stride;
            float want=q4?restrata::nemotron::q4_dot(p,input.data(),cols)
                         :restrata::nemotron::q8_dot(p,input.data(),cols);
            if(relu2) { want=std::max(want,0.f); want*=want; }
            if(!std::isfinite(out[row]) || std::abs(out[row]-want)>2e-4f*(1.f+std::abs(want))) {
                std::cerr<<"row "<<row<<" GPU="<<out[row]<<" CPU="<<want<<'\n'; std::exit(1);
            }
        }
    }
}
// Small, complete shared + two routed branches with independent scalar dots.
// Selection is supplied by the host; this does not test router math or caches.
static void moe_toy() {
    constexpr int E=32,H=64,S=64,N=2;
    auto make=[](int rows,int cols,bool q4,int seed) {
        const size_t block=q4?18:34, stride=size_t(cols/32)*block;
        std::vector<std::uint8_t> data(rows*stride);
        for(int row=0;row<rows;++row) for(int b=0;b<cols/32;++b) {
            auto* p=data.data()+size_t(row)*stride+size_t(b)*block;
            p[0]=0; p[1]=0x24; // fp16 0.015625
            for(size_t j=2;j<block;++j) p[j]=std::uint8_t((seed+row*7+b*11+j*3)&255);
        }
        return data;
    };
    auto su=make(S,E,false,2),sd=make(E,S,false,3);
    std::vector<std::vector<std::uint8_t>> ups,downs;
    for(int i=0;i<N;++i) { ups.push_back(make(H,E,true,7+i)); downs.push_back(make(E,H,true,15+i)); }
    std::vector<float> x(E); for(int i=0;i<E;++i) x[i]=std::cos(float(i)*0.2f);
    auto branch=[&](const auto& up,const auto& down,int width,bool q4) {
        std::vector<float> mid(width),y(E);
        size_t up_stride=size_t(E/32)*(q4?18:34), down_stride=size_t(width/32)*(q4?18:34);
        for(int i=0;i<width;++i) {
            auto* p=up.data()+size_t(i)*up_stride;
            float v=q4?restrata::nemotron::q4_dot(p,x.data(),E):restrata::nemotron::q8_dot(p,x.data(),E);
            v=std::max(0.f,v); mid[i]=v*v;
        }
        for(int i=0;i<E;++i) {
            auto* p=down.data()+size_t(i)*down_stride;
            y[i]=q4?restrata::nemotron::q4_dot(p,mid.data(),width):restrata::nemotron::q8_dot(p,mid.data(),width);
        }
        return y;
    };
    auto want=branch(su,sd,S,false);
    const float weights[N]={0.75f,1.75f};
    for(int k=0;k<N;++k) { auto y=branch(ups[k],downs[k],H,true); for(int i=0;i<E;++i) want[i]+=weights[k]*y[i]; }
    Device dx(E*sizeof(float)),dy(E*sizeof(float)),dsm(S*sizeof(float)),dem(H*sizeof(float)),deo(E*sizeof(float));
    Device dsu(su.size()),dsd(sd.size()),du0(ups[0].size()),du1(ups[1].size()),dd0(downs[0].size()),dd1(downs[1].size());
    auto put=[](void* dst,const auto& v) { check(hipMemcpy(dst,v.data(),v.size()*sizeof(v[0]),hipMemcpyHostToDevice)); };
    put(dx.p,x); put(dsu.p,su); put(dsd.p,sd); put(du0.p,ups[0]); put(du1.p,ups[1]); put(dd0.p,downs[0]); put(dd1.p,downs[1]);
    nh::ExpertView selected[N]={{static_cast<std::uint8_t*>(du0.p),static_cast<std::uint8_t*>(dd0.p),weights[0]},
                                {static_cast<std::uint8_t*>(du1.p),static_cast<std::uint8_t*>(dd1.p),weights[1]}};
    check(nh::selected_moe(static_cast<float*>(dx.p),static_cast<float*>(dy.p),E,H,S,
          static_cast<std::uint8_t*>(dsu.p),static_cast<std::uint8_t*>(dsd.p),selected,N,
          static_cast<float*>(dsm.p),static_cast<float*>(dem.p),static_cast<float*>(deo.p),nullptr));
    check(hipDeviceSynchronize()); std::vector<float> got(E);
    check(hipMemcpy(got.data(),dy.p,E*sizeof(float),hipMemcpyDeviceToHost));
    for(int i=0;i<E;++i) if(!std::isfinite(got[i]) || std::abs(got[i]-want[i])>1e-3f*(1.f+std::abs(want[i]))) {
        std::cerr<<"MoE element "<<i<<" GPU="<<got[i]<<" CPU="<<want[i]<<'\n'; std::exit(1);
    }
}
int main() {
    if(nh::matvec(nullptr,nullptr,nullptr,1,32,true,false,nullptr)!=hipErrorInvalidValue) return 1;
    run(13,256,true); run(13,256,false);
    // Full observed routed-up and shared-up dimensions, synthetic weights.
    run(1856,2688,true); run(3712,2688,false);
    moe_toy();
    std::cout<<"Synthetic Nemotron Q4_0/Q8_0 HIP matvec vs CPU: OK; no model tested\n";
}
