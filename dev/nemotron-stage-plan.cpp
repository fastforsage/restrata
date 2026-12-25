// Synthetic full-shape GGUF -> routing plan -> mocked HIP staging; no GPU.
#include "../engine-reference/nemotron_moe_runner_hip.hpp"
#include "../poly-nemotron/nemotron_gpu.cu"
#include <cassert>
#include <cstring>
#include <iostream>
#include <limits>
#include <vector>
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    restrata::nemotron::WeightsView w(argv[1]);
    std::vector<float> x(2688,1.f);
    auto plan=restrata::nemotron::plan_moe(w,1,x,[](size_t n,const auto& fn) {
        for(size_t i=0;i<n;++i) fn(i);
    });
    assert(plan.layer==1 && plan.owner==&w);
    auto reference=restrata::nemotron::stream_moe_parallel(w,1,x,[](size_t n,const auto& fn) {
        for(size_t i=0;i<n;++i) fn(i);
    });
    assert(reference.size()==2688 && std::isfinite(reference[0]) && reference[0]>1.f);
    auto plan2=plan; plan2.layer=3;
    auto plan3=plan; plan3.layer=6;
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
    auto invalid=plan; invalid.owner=nullptr;
    assert(restrata::nemotron_hip::stage_plan(stage,invalid)==hipErrorInvalidValue);
    assert(stage.bytes()==0 && fake_allocs==0);
    assert(restrata::nemotron_hip::stage_plan(stage,plan)==hipSuccess);
    invalid=plan; invalid.layer=-1;
    assert(restrata::nemotron_hip::stage_plan(stage,invalid)==hipErrorInvalidValue);
    assert(stage.bytes()==0 && fake_allocs==0);
    assert(restrata::nemotron_hip::stage_plan(stage,plan)==hipSuccess);
    invalid=plan; invalid.experts.pop_back();
    assert(restrata::nemotron_hip::stage_plan(stage,invalid)==hipErrorInvalidValue);
    // Invalid plans discard the prior stage to prevent accidental stale use.
    assert(stage.bytes()==0 && fake_allocs==0);
    // Guard against mutable plans that keep valid byte lengths while changing
    // their keys or backing views: cache hits would otherwise return stale data.
    {
        using restrata::nemotron_hip::CachedMoe;
        CachedMoe cache(6); assert(cache.allocate()==hipSuccess);
        fake_copies=0; assert(cache.stage_checked(w,plan)==hipSuccess && fake_copies==14);
        assert(cache.hits()==0 && cache.misses()==6 && cache.shared_misses()==1 && cache.shared_hits()==0 && cache.uploaded()==expected);
        auto wrong=plan; wrong.layer=3;
        assert(cache.stage_checked(w,wrong)==hipErrorInvalidValue && fake_copies==14);
        float v=0; assert(cache.run(&v,&v,&v,&v,&v,nullptr)==hipErrorInvalidValue);
        wrong=plan; wrong.experts[0].selection.index=0;
        assert(cache.stage_checked(w,wrong)==hipErrorInvalidValue && fake_copies==14);
        wrong=plan; wrong.experts[0].up=wrong.experts[1].up;
        assert(cache.stage_checked(w,wrong)==hipErrorInvalidValue && fake_copies==14);
        wrong=plan; wrong.shared_down=w.matrix("blk.3.ffn_down_shexp.weight");
        assert(cache.stage_checked(w,wrong)==hipErrorInvalidValue && fake_copies==14);
        wrong=plan; wrong.layer=5; // attention, not MoE
        assert(cache.stage_checked(w,wrong)==hipErrorInvalidValue && fake_copies==14);
        restrata::nemotron::WeightsView other(argv[1]);
        assert(cache.stage_checked(other,plan)==hipErrorInvalidValue && fake_copies==14);
        assert(cache.stage_checked(w,plan)==hipSuccess && fake_copies==14);
        assert(cache.hits()==6 && cache.misses()==6 && cache.shared_hits()==1 && cache.uploaded()==expected);
        auto actual3=restrata::nemotron::plan_moe(w,3,x,[](size_t n,const auto& fn) {
            for(size_t i=0;i<n;++i) fn(i);
        });
        assert(cache.stage_checked(w,actual3)==hipSuccess && fake_copies==28);
        assert(cache.stage_checked(w,plan)==hipSuccess && fake_copies==42);
        wrong=plan; wrong.experts[0].selection.weight=std::numeric_limits<float>::infinity();
        assert(cache.stage_checked(w,wrong)==hipErrorInvalidValue && fake_copies==42);
    }
    assert(fake_allocs==0);
    using restrata::nemotron_hip::CachedMoe;
    for(size_t capacity:{size_t(0),size_t(5),size_t(513)}) {
        bool rejected=false;
        try { CachedMoe bad(capacity); } catch(const std::invalid_argument&) { rejected=true; }
        assert(rejected);
    }
    {
        CachedMoe cache(6);
        fake_fail_malloc=1; assert(cache.allocate()==hipErrorOutOfMemory); fake_fail_malloc=0;
        assert(cache.allocate()==hipSuccess && cache.bytes()==expected && fake_allocs==1);
        assert(cache.allocate()==hipErrorInvalidValue && fake_allocs==1);
        fake_copies=0; assert(cache.stage(plan)==hipSuccess && fake_copies==14);
        const auto* device=static_cast<const std::uint8_t*>(fake_last);
        size_t offset=0;
        auto check_copied=[&](const auto& view) {
            assert(std::memcmp(device+offset,view.data,view.bytes)==0); offset+=view.bytes;
        };
        check_copied(plan.shared_up); check_copied(plan.shared_down);
        for(const auto& expert:plan.experts) { check_copied(expert.up); check_copied(expert.down); }
        assert(offset==expected);
        fake_copies=0; assert(cache.stage(plan)==hipSuccess && fake_copies==0);
        auto wrong_owner=plan; wrong_owner.owner=&cache;
        assert(cache.stage(wrong_owner)==hipErrorInvalidValue && fake_copies==0);
        wrong_owner.owner=nullptr;
        assert(cache.stage(wrong_owner)==hipErrorInvalidValue && fake_copies==0);
        assert(cache.stage(plan)==hipSuccess && fake_copies==0);
        auto changed=plan; changed.experts[0].selection.index=0;
        changed.experts[0].up=w.matrix("blk.1.ffn_up_exps.weight",0);
        fake_copies=0; assert(cache.stage(changed)==hipSuccess && fake_copies==2);
        // The oldest slot was replaced; all later requested hits stayed put.
        offset=plan.shared_up.bytes+plan.shared_down.bytes;
        check_copied(changed.experts[0].up); check_copied(changed.experts[0].down);
        for(size_t i=1;i<plan.experts.size();++i) {
            check_copied(plan.experts[i].up); check_copied(plan.experts[i].down);
        }
        assert(offset==expected);
        fake_copies=0; assert(cache.stage(plan2)==hipSuccess && fake_copies==14);
        auto bad=plan; bad.experts[0].selection.weight=-1;
        assert(cache.stage(bad)==hipErrorInvalidValue);
        bad=plan; bad.experts[0].selection.index=bad.experts[1].selection.index;
        assert(cache.stage(bad)==hipErrorInvalidValue);
        bad=plan; bad.experts[0].selection.index=128;
        assert(cache.stage(bad)==hipErrorInvalidValue);
        float v=0; assert(cache.run(&v,&v,&v,&v,&v,nullptr)==hipErrorInvalidValue);
        assert(cache.stage(plan)==hipSuccess);
        fake_copies=0; fake_fail_copy=3;
        assert(cache.stage(plan2)==hipErrorUnknown);
        fake_fail_copy=0;
        // A partial overwrite poisons the object; it must not be reused.
        assert(cache.stage(plan)==hipErrorInvalidValue);
        assert(cache.run(&v,&v,&v,&v,&v,nullptr)==hipErrorInvalidValue);
    }
    assert(fake_allocs==0);
    {
        CachedMoe cache(6); assert(cache.allocate()==hipSuccess);
        assert(cache.stage(plan)==hipSuccess);
        float v=0;
        // Fake launch does not execute GPU work. A failed sync poisons reuse.
        fake_sync_result=hipErrorUnknown;
        assert(cache.run(&v,&v,&v,&v,&v,nullptr)==hipErrorUnknown);
        fake_sync_result=hipSuccess;
        assert(cache.stage(plan)==hipErrorInvalidValue);
    }
    assert(fake_allocs==0);
    for(float nonfinite:{std::numeric_limits<float>::quiet_NaN(),std::numeric_limits<float>::infinity(),
                         -std::numeric_limits<float>::infinity()}) {
        CachedMoe cache(6); assert(cache.allocate()==hipSuccess && cache.stage(plan)==hipSuccess);
        std::vector<float> input(2688), output(2688), sm(3712), em(1856), eo(2688);
        // Fake launches do no GPU math, but full output readback is exercised.
        assert(cache.run(input.data(),output.data(),sm.data(),em.data(),eo.data(),nullptr)==hipSuccess);
        output[7]=nonfinite;
        assert(cache.run(input.data(),output.data(),sm.data(),em.data(),eo.data(),nullptr)==hipErrorUnknown);
        assert(cache.stage(plan)==hipErrorInvalidValue); // nonfinite result poisons cache
    }
    assert(fake_allocs==0);
    {
        CachedMoe cache(6); assert(cache.allocate()==hipSuccess && cache.stage(plan)==hipSuccess);
        std::vector<float> input(2688), output(2688), sm(3712), em(1856), eo(2688);
        fake_copies=0; fake_fail_copy=1; // the post-run output readback
        assert(cache.run(input.data(),output.data(),sm.data(),em.data(),eo.data(),nullptr)==hipErrorUnknown);
        fake_fail_copy=0;
        assert(cache.stage(plan)==hipErrorInvalidValue);
    }
    assert(fake_allocs==0);
    // Two shared slots plus twelve expert slots retain both layer sets. The
    // caller owns model identity; these synthetic plans use the same fixture.
    {
        CachedMoe cache(12,2); assert(cache.allocate()==hipSuccess);
        assert(cache.bytes()==2*expected);
        fake_copies=0; assert(cache.stage(plan)==hipSuccess && fake_copies==14);
        fake_copies=0; assert(cache.stage(plan2)==hipSuccess && fake_copies==14);
        fake_copies=0; assert(cache.stage(plan)==hipSuccess && fake_copies==0);
        fake_copies=0; assert(cache.stage(plan2)==hipSuccess && fake_copies==0);
        // Third layer evicts least-recently-used shared and expert entries.
        fake_copies=0; assert(cache.stage(plan3)==hipSuccess && fake_copies==14);
        fake_copies=0; assert(cache.stage(plan2)==hipSuccess && fake_copies==0);
    }
    assert(fake_allocs==0);
    // Full runner orchestration on host shim: copy normalized input, route,
    // validate borrowed slices, stage misses, execute and read back output.
    // Shim launches perform no computation: numerical GPU parity is separate.
    {
        using restrata::nemotron_hip::MoeRunner;
        auto serial=[](size_t n,const auto& fn) { for(size_t i=0;i<n;++i) fn(i); };
        std::vector<float> in(2688,1.f), out(2688);
        MoeRunner runner(w,6);
        assert(runner.allocate()==hipSuccess && fake_allocs==2);
        assert(runner.allocate()==hipErrorInvalidValue);
        fake_copies=0;
        assert(runner.run(1,in.data(),out.data(),nullptr,serial)==hipSuccess && fake_copies==16);
        assert(runner.run(1,in.data(),out.data(),nullptr,serial)==hipSuccess && fake_copies==18);
        in[3]=std::numeric_limits<float>::quiet_NaN();
        assert(runner.run(1,in.data(),out.data(),nullptr,serial)==hipErrorInvalidValue);
        assert(std::strcmp(runner.last_error(),"routing: nonfinite input")==0);
        in[3]=1.f;
        assert(runner.run(1,in.data(),out.data(),nullptr,serial)==hipErrorInvalidValue);
    }
    assert(fake_allocs==0);
    {
        using restrata::nemotron_hip::MoeRunner;
        auto serial=[](size_t n,const auto& fn) { for(size_t i=0;i<n;++i) fn(i); };
        std::vector<float> in(2688,1.f), out(2688);
        MoeRunner runner(w,6); assert(runner.allocate()==hipSuccess);
        fake_copies=0; fake_fail_copy=2; // first staged weight copy after input readback
        assert(runner.run(1,in.data(),out.data(),nullptr,serial)==hipErrorUnknown);
        fake_fail_copy=0;
        assert(runner.run(1,in.data(),out.data(),nullptr,serial)==hipErrorInvalidValue);
    }
    assert(fake_allocs==0);
    {
        using restrata::nemotron_hip::MoeRunner;
        auto serial=[](size_t n,const auto& fn) { for(size_t i=0;i<n;++i) fn(i); };
        std::vector<float> in(2688,1.f), out(2688);
        MoeRunner runner(w,6); assert(runner.allocate()==hipSuccess);
        fake_sync_result=hipErrorUnknown;
        assert(runner.run(1,in.data(),out.data(),nullptr,serial)==hipErrorUnknown);
        fake_sync_result=hipSuccess;
        assert(runner.run(1,in.data(),out.data(),nullptr,serial)==hipErrorInvalidValue);
    }
    assert(fake_allocs==0);
    {
        using restrata::nemotron_hip::MoeRunner;
        MoeRunner runner(w,6);
        fake_malloc_calls=0; fake_fail_malloc_at=2;
        assert(runner.allocate()==hipErrorOutOfMemory && fake_allocs==1);
        fake_fail_malloc_at=0;
        assert(runner.allocate()==hipErrorInvalidValue); // one-shot after partial allocation
    }
    assert(fake_allocs==0);
    // Same exported bridge the disabled engine draft calls; host shim only.
    {
        std::vector<float> in(2688,1.f), out(2688);
        void* runner=nullptr;
        assert(strata::poly::nemotron_gpu_create(w,nullptr,1536)==hipErrorInvalidValue);
        fake_free_bytes=size_t(3645)<<20;
        fake_malloc_calls=0; fake_fail_malloc_at=1;
        assert(strata::poly::nemotron_gpu_create(w,&runner,1536)==hipSuccess && runner && fake_allocs==2);
        strata::poly::nemotron_gpu_destroy(runner); runner=nullptr;
        fake_fail_malloc_at=0; fake_free_bytes=size_t(3637)<<20;
        assert(fake_allocs==0);
        assert(strata::poly::nemotron_gpu_run(nullptr,1,in.data(),out.data(),nullptr)==hipErrorInvalidValue);
        assert(strata::poly::nemotron_gpu_create(w,&runner,1536)==hipSuccess && runner && fake_allocs==2);
        fake_copies=0;
        assert(strata::poly::nemotron_gpu_run(runner,1,in.data(),out.data(),nullptr)==hipSuccess && fake_copies==16);
        assert(strata::poly::nemotron_gpu_run(runner,1,in.data(),out.data(),nullptr)==hipSuccess && fake_copies==18);
        strata::poly::nemotron_gpu_destroy(runner);
    }
    assert(fake_allocs==0);
    std::cout<<"Synthetic GGUF route and mocked staging: OK; no GPU tested\n";
}
