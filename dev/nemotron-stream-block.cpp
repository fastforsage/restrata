#include "../poly-nemotron/stream_block.hpp"
#include <cassert>
#include <cmath>
#include <iostream>
#include <limits>
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    using namespace restrata::nemotron;
    WeightsView w(argv[1]);
    std::vector<float> x(2688,1.f);
    const float n=1.f/std::sqrt(1.f+1e-5f);
    for(int layer:{0,1,5}) {
        StreamBlock b(w,layer,2);
        auto first=b.step(x);
        // Only the attention fixture has a nonzero branch output.
        assert(std::abs(first[0]-(1.f+(layer==5 ? n : 0.f)))<1e-5f);
        for(size_t i=1;i<first.size();i++) assert(first[i]==1.f);
        StreamBlock snapshot(b);
        auto second=b.step(x); assert(second==snapshot.step(x));
        b.reset(); assert(first==b.step(x));
        x[0]=std::numeric_limits<float>::quiet_NaN();
        try { (void)b.step(x); assert(false); } catch(const std::invalid_argument&) {}
        x[0]=1.f; assert(b.step(x)==second);
    }
    try { StreamBlock bad(w,52,2); assert(false); } catch(const std::invalid_argument&) {}
    std::cout<<"Full-shape synthetic GGUF block dispatch, residual, snapshots and reset: OK\n";
}
