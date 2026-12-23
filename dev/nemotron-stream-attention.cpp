#include "../poly-nemotron/stream_attention.hpp"
#include <cassert>
#include <iostream>
#include <limits>
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    using namespace restrata::nemotron;
    WeightsView w(argv[1]); StreamAttention a(w,5,2);
    std::vector<float> x(2688,0.f); x[0]=1.f;
    auto first=a.step(x); assert(first[0]==1.f && a.position()==1);
    x[0]=3.f; auto second=a.step(x); assert(second[0]==2.f && a.position()==2);
    for(size_t i=1;i<second.size();++i) assert(second[i]==0.f);
    try { (void)a.step(x); assert(false); } catch(const std::invalid_argument&) {}
    assert(a.position()==2);
    a.reset(); assert(a.position()==0);
    x[0]=std::numeric_limits<float>::quiet_NaN();
    try { (void)a.step(x); assert(false); } catch(const std::invalid_argument&) {}
    assert(a.position()==0);
    x[0]=1.f; assert(a.step(x)==first);
    try { StreamAttention bad(w,1,2); assert(false); } catch(const std::invalid_argument&) {}
    std::cout<<"Full-shape synthetic GGUF streamed attention and cache lifecycle: OK\n";
}
