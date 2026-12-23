// Host-only HIP shim test: staging copies/cleanup and failure paths. No GPU.
#include "../engine-reference/nemotron_moe_stage_hip.hpp"
#include <cassert>
#include <cstring>
#include <limits>
#include <vector>
using namespace restrata::nemotron_hip;
int main() {
    constexpr size_t Q8=32*34, Q4=32*18;
    std::vector<std::uint8_t> su(Q8,1), sd(Q8,2), eu(Q4,3), ed(Q4,4), eu2(Q4,5), ed2(Q4,6);
    HostMatrix up{su.data(),su.size()}, down{sd.data(),sd.size()};
    HostExpert e[2]={{{eu.data(),eu.size()},{ed.data(),ed.size()},0.5f},
                     {{eu2.data(),eu2.size()},{ed2.data(),ed2.size()},2.f}};
    {
        StagedMoe stage;
        assert(stage.run(nullptr,nullptr,nullptr,nullptr,nullptr,nullptr)==hipErrorInvalidValue);
        assert(stage.stage(32,32,32,up,down,e,2)==hipSuccess);
        assert(stage.bytes()==2*Q8+4*Q4 && fake_allocs==1 && fake_copies==6);
        auto* copied=static_cast<std::uint8_t*>(fake_last);
        size_t off=0;
        for(const auto* v : {&su,&sd,&eu,&ed,&eu2,&ed2}) {
            assert(std::memcmp(copied+off,v->data(),v->size())==0); off+=v->size();
        }
        // Invalid run must reject before any kernel; it still synchronizes.
        assert(stage.run(nullptr,nullptr,nullptr,nullptr,nullptr,nullptr)==hipErrorInvalidValue);
        assert(fake_sync==1);
        float dummy=0.f;
        // The shim checks launch signatures but does not execute kernels.
        assert(stage.run(&dummy,&dummy,&dummy,&dummy,&dummy,nullptr)==hipSuccess && fake_sync==2);
        fake_launch_error=hipErrorUnknown;
        assert(stage.run(&dummy,&dummy,&dummy,&dummy,&dummy,nullptr)==hipErrorUnknown && fake_sync==3);
        fake_launch_error=hipSuccess; fake_sync_result=hipErrorUnknown;
        assert(stage.run(&dummy,&dummy,&dummy,&dummy,&dummy,nullptr)==hipErrorUnknown && fake_sync==4);
        fake_sync_result=hipSuccess;
        auto bad=e[1]; e[1].weight=std::numeric_limits<float>::quiet_NaN();
        assert(stage.stage(32,32,32,up,down,e,2)==hipErrorInvalidValue);
        assert(stage.bytes()==0 && fake_allocs==0); e[1]=bad;
        e[0].up.bytes--;
        assert(stage.stage(32,32,32,up,down,e,2)==hipErrorInvalidValue && fake_allocs==0);
        e[0].up.bytes++;
        assert(stage.stage(32,32,32,up,down,e,129)==hipErrorInvalidValue && fake_allocs==0);
        fake_fail_malloc=1;
        assert(stage.stage(32,32,32,up,down,e,2)==hipErrorOutOfMemory && fake_allocs==0);
        fake_fail_malloc=0;
        for(int failure=1;failure<=6;++failure) {
            fake_copies=0; fake_fail_copy=failure;
            assert(stage.stage(32,32,32,up,down,e,2)==hipErrorUnknown);
            assert(fake_allocs==0 && stage.bytes()==0);
        }
        fake_fail_copy=0; fake_copies=0;
        assert(stage.stage(32,32,32,up,down,e,2)==hipSuccess && fake_allocs==1);
    }
    assert(fake_allocs==0);
}
