// Synthetic full-shape GGUF -> routing plan -> mocked HIP staging; no GPU.
#include "../engine-reference/nemotron_moe_cache_hip.hpp"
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
    using restrata::nemotron_hip::CachedMoe;
    {
        CachedMoe cache(6);
        fake_fail_malloc=1; assert(cache.allocate()==hipErrorOutOfMemory); fake_fail_malloc=0;
        assert(cache.allocate()==hipSuccess && cache.bytes()==expected && fake_allocs==1);
        fake_copies=0; assert(cache.stage(1,plan)==hipSuccess && fake_copies==14);
        fake_copies=0; assert(cache.stage(1,plan)==hipSuccess && fake_copies==0);
        auto changed=plan; changed.experts[0].selection.index=0;
        fake_copies=0; assert(cache.stage(1,changed)==hipSuccess && fake_copies==2);
        fake_copies=0; assert(cache.stage(2,plan)==hipSuccess && fake_copies==14);
        auto bad=plan; bad.experts[0].selection.weight=-1;
        assert(cache.stage(1,bad)==hipErrorInvalidValue);
        float v=0; assert(cache.run(&v,&v,&v,&v,&v,nullptr)==hipErrorInvalidValue);
        assert(cache.stage(1,plan)==hipSuccess);
        fake_copies=0; fake_fail_copy=3;
        assert(cache.stage(2,plan)==hipErrorUnknown);
        fake_fail_copy=0;
        // A partial overwrite poisons the object; it must not be reused.
        assert(cache.stage(1,plan)==hipErrorInvalidValue);
        assert(cache.run(&v,&v,&v,&v,&v,nullptr)==hipErrorInvalidValue);
    }
    assert(fake_allocs==0);
    {
        CachedMoe cache(6); assert(cache.allocate()==hipSuccess);
        assert(cache.stage(1,plan)==hipSuccess);
        float v=0;
        // Fake launch does not execute GPU work. A failed sync poisons reuse.
        fake_sync_result=hipErrorUnknown;
        assert(cache.run(&v,&v,&v,&v,&v,nullptr)==hipErrorUnknown);
        fake_sync_result=hipSuccess;
        assert(cache.stage(1,plan)==hipErrorInvalidValue);
    }
    assert(fake_allocs==0);
    std::cout<<"Synthetic GGUF route and mocked staging: OK; no GPU tested\n";
}
