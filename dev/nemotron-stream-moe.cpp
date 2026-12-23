// Full-size synthetic layer test; no real weights and no GPU.
#include "../poly-nemotron/stream_moe.hpp"
#include <cassert>
#include <cmath>
#include <iostream>
#include <limits>
#include <thread>
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    restrata::nemotron::WeightsView w(argv[1]);
    std::vector<float> x(2688,1.f);
    auto plan=restrata::nemotron::plan_moe(w,1,x,[](size_t n,const auto& fn) {
        for(size_t i=0;i<n;++i) fn(i);
    });
    assert(plan.layer==1 && plan.owner==&w && plan.experts.size()==6);
    assert(plan.shared_up.bytes==size_t(3712)*2856 && plan.shared_down.bytes==size_t(2688)*3944);
    float sum=0.f;
    for(size_t k=0;k<6;++k) {
        const auto& e=plan.experts[k];
        assert(e.selection.index==127-k && e.up.bytes==size_t(1856)*1512 && e.down.bytes==size_t(2688)*1044);
        assert(e.up.data==w.matrix("blk.1.ffn_up_exps.weight",int(e.selection.index)).data);
        assert(e.down.data==w.matrix("blk.1.ffn_down_exps.weight",int(e.selection.index)).data);
        sum+=e.selection.weight;
    }
    assert(std::abs(sum-2.5f)<1e-5f);
    auto serial=[](size_t n,const auto& fn) { for(size_t i=0;i<n;++i) fn(i); };
    try { (void)restrata::nemotron::plan_moe(w,0,x,serial); assert(false); } catch(const std::invalid_argument&) {}
    try { (void)restrata::nemotron::plan_moe(w,1,{1.f},serial); assert(false); } catch(const std::invalid_argument&) {}
    auto invalid=x; invalid[0]=std::numeric_limits<float>::quiet_NaN();
    try { (void)restrata::nemotron::plan_moe(w,1,invalid,serial); assert(false); } catch(const std::invalid_argument&) {}
    auto out=restrata::nemotron::stream_moe(w,1,x);
    // Selection biases are e/100 while logits are zero. Expert 127 is
    // the sole nonzero routed branch;
    // shared and routed each evaluate to 2688² in output component zero.
    const double w127=2.5/6.0;
    const double expected=2688.0*2688.0*(1.0+w127);
    assert(std::abs(out[0]-expected)<0.0001*expected);
    for(size_t i=1;i<out.size();i++) assert(out[i]==0.f);
    auto concurrent=restrata::nemotron::stream_moe_parallel(w,1,x,[](size_t n,const auto& fn) {
        std::vector<std::thread> pool;
        for(size_t worker=0;worker<4;worker++) pool.emplace_back([&,worker] {
            for(size_t i=worker;i<n;i+=4) fn(i);
        });
        for(auto& thread:pool) thread.join();
    });
    assert(concurrent==out);
    bool runner_returned=false;
    try {
        (void)restrata::nemotron::stream_moe_parallel(w,1,x,[&](size_t n,const auto& fn) {
            fn(n); // deliberately invalid row: exception must not escape worker callback
            runner_returned=true;
        });
        assert(false);
    } catch(const std::runtime_error&) { assert(runner_returned); }
    try { (void)restrata::nemotron::stream_moe(w,0,x); assert(false); } catch(const std::invalid_argument&) {}
    try { (void)restrata::nemotron::stream_moe(w,1,{1}); assert(false); } catch(const std::invalid_argument&) {}
    std::cout << "Full-shape synthetic GGUF streamed MoE: OK\n";
}
