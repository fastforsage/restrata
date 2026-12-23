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
int main() {
    if(nh::matvec(nullptr,nullptr,nullptr,1,32,true,false,nullptr)!=hipErrorInvalidValue) return 1;
    run(13,256,true); run(13,256,false);
    // Full observed routed-up and shared-up dimensions, synthetic weights.
    run(1856,2688,true); run(3712,2688,false);
    std::cout<<"Synthetic Nemotron Q4_0/Q8_0 HIP matvec vs CPU: OK; no model tested\n";
}
