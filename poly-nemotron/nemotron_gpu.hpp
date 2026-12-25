// Internal bridge for the disabled Nemotron engine draft. The runner is bound
// to a live immutable WeightsView and one HIP device. Not a public ABI.
#pragma once
#include <cstddef>
namespace restrata::nemotron { class WeightsView; }
namespace strata::poly {
int nemotron_gpu_create(const restrata::nemotron::WeightsView& weights,void** result, size_t reserve_mib);
int nemotron_gpu_run(void* runner,int layer,const float* input,float* output,void* stream);
const char* nemotron_gpu_error(void* runner) noexcept;
void nemotron_gpu_destroy(void* runner) noexcept;
}
