// Experimental bridge between the GGUF CPU routing plan and HIP staging.
// Not included in or registered with the engine.
#pragma once
#include "nemotron_moe_stage_hip.hpp"
#include "../poly-nemotron/stream_moe.hpp"
namespace restrata::nemotron_hip {
inline hipError_t stage_plan(StagedMoe& staging,const restrata::nemotron::MoePlan& plan) {
    if(!plan.owner || plan.layer<0 || plan.layer>=52 || plan.experts.size()!=6) { staging.discard(); return hipErrorInvalidValue; }
    std::array<HostExpert,6> host{};
    for(size_t i=0;i<host.size();++i) {
        const auto& e=plan.experts[i];
        host[i]={{e.up.data,e.up.bytes},{e.down.data,e.down.bytes},e.selection.weight};
    }
    return staging.stage(2688,1856,3712,
                         {plan.shared_up.data,plan.shared_up.bytes},
                         {plan.shared_down.data,plan.shared_down.bytes},host.data(),int(host.size()));
}
} // namespace restrata::nemotron_hip
