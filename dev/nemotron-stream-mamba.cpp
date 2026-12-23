#include "../poly-nemotron/stream_mamba.hpp"
#include <cassert>
#include <cmath>
#include <iostream>
#include <limits>
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    using namespace restrata::nemotron;
    WeightsView w(argv[1]); StreamMamba m(w,0);
    std::vector<float> x(2688,0.f); x[0]=1.f;
    auto first=m.step(x); auto second=m.step(x);
    const auto s=restrata::reference::silu(1.f);
    auto expected=[&](float v,float previous) {
        float y=restrata::reference::silu(v);
        const float state=previous+std::log(2.f)*y*s;
        const float a=s*(y+state*s);
        return a/std::sqrt(a*a/512.f+1e-5f);
    };
    const float state1=std::log(2.f)*s*s;
    assert(std::abs(first[0]-expected(1.f,0.f))<1e-4f);
    assert(std::abs(second[0]-expected(2.f,state1))<1e-4f);
    for(size_t i=1;i<second.size();++i) assert(second[i]==0.f);
    m.reset(); auto repeated=m.step(x); assert(repeated==first);
    x[0]=std::numeric_limits<float>::quiet_NaN();
    try { (void)m.step(x); assert(false); } catch(const std::invalid_argument&) {}
    x[0]=1.f; assert(m.step(x)==second);
    try { StreamMamba bad(w,1); assert(false); } catch(const std::invalid_argument&) {}
    std::cout<<"Full-shape synthetic GGUF streamed Mamba and state lifecycle: OK\n";
}
