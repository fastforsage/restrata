// Full-size synthetic layer test; no real weights and no GPU.
#include "../poly-nemotron/stream_moe.hpp"
#include <cassert>
#include <cmath>
#include <iostream>
#include <thread>
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    restrata::nemotron::WeightsView w(argv[1]);
    std::vector<float> x(2688,1.f);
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
