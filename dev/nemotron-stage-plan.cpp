// Synthetic full-shape GGUF -> routing plan -> mocked HIP staging; no GPU.
#include "../engine-reference/nemotron_moe_stage_bridge.hpp"
#include <cassert>
#include <cstring>
#include <iostream>
#include <vector>
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    restrata::nemotron::WeightsView w(argv[1]);
    std::vector<float> x(2688,1.f);
    auto plan=restrata::nemotron::plan_moe(w,1,x,[](size_t n,const auto& fn) {
        for(size_t i=0;i<n;++i) fn(i);
    });
    restrata::nemotron_hip::StagedMoe stage;
    assert(restrata::nemotron_hip::stage_plan(stage,plan)==hipSuccess);
    size_t expected=plan.shared_up.bytes+plan.shared_down.bytes;
    for(auto& e:plan.experts) expected+=e.up.bytes+e.down.bytes;
    assert(stage.bytes()==expected && fake_allocs==1 && fake_copies==14);
    const auto* p=static_cast<const std::uint8_t*>(fake_last);
    size_t off=0;
    auto same=[&](const auto& view) { assert(std::memcmp(p+off,view.data,view.bytes)==0); off+=view.bytes; };
    same(plan.shared_up); same(plan.shared_down);
    for(auto& e:plan.experts) { same(e.up); same(e.down); }
    assert(off==expected);
    auto invalid=plan; invalid.experts.pop_back();
    assert(restrata::nemotron_hip::stage_plan(stage,invalid)==hipErrorInvalidValue);
    // Invalid plans discard the prior stage to prevent accidental stale use.
    assert(stage.bytes()==0 && fake_allocs==0);
    std::cout<<"Synthetic GGUF route and mocked staging: OK; no GPU tested\n";
}
