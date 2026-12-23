// Synthetic-only GGUF loader test. Reads known markers from a sparse fixture.
#include "../poly-nemotron/weights.hpp"
#include "../poly-nemotron/quant_moe.hpp"
#include <algorithm>
#include <cassert>
#include <iostream>
#include <stdexcept>
template <typename F> void must_fail(F f) { bool failed=false; try {f();} catch(const std::runtime_error&) {failed=true;} assert(failed); }
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    restrata::nemotron::WeightsView w(argv[1]);
    const auto name="blk.1.ffn_up_exps.weight";
    auto a=w.row(name,3,7), b=w.row(name,3,8);
    assert(a.bytes==1512 && b.bytes==1512);
    std::vector<float> x(2688,1.f);
    assert(restrata::nemotron::q4_dot(a.data,x.data(),x.size())==2688.f);
    assert(restrata::nemotron::q4_dot(b.data,x.data(),x.size())==-2688.f);
    auto q=w.row("blk.5.attn_k.weight",2);
    assert(q.bytes==2856 && restrata::nemotron::q8_dot(q.data,x.data(),x.size())==2688.f);
    auto vec=w.f32("blk.0.ssm_a");
    assert(vec.size()==64); for(int i=0;i<64;i++) assert(vec[i]==float(i));
    must_fail([&]{w.row(name,3);}); must_fail([&]{w.row(name,3,128);});
    must_fail([&]{w.row(name,1856,0);}); must_fail([&]{w.row("blk.5.attn_k.weight",0,0);});
    must_fail([&]{w.row("output_norm.weight",0);}); must_fail([&]{w.row("unknown",0);});
    must_fail([&]{w.f32(name);}); must_fail([&]{w.f32("blk.1.ffn_gate_inp.weight");});
    std::cout << "Native synthetic GGUF Q4 expert rows, Q8 rows and F32 weights: OK\n";
}
