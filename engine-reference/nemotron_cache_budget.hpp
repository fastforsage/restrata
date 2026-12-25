// Bounded allocation policy for the experimental single-device MoE cache.
// Free-memory snapshots and payload estimates do not guarantee a later fit.
#pragma once
#include <algorithm>
#include <cstddef>
#include <limits>

namespace restrata::nemotron {
struct CacheSizing { size_t experts, shared, bytes; };
constexpr size_t expert_bytes = 5612544;
constexpr size_t shared_bytes = 21202944;
constexpr size_t minimum_cache_bytes = 6*expert_bytes+shared_bytes;
inline CacheSizing size_cache(size_t free_bytes, size_t reserve_mib) {
    constexpr size_t mib = size_t(1)<<20;
    // In addition to the configured reserve, leave 2 GiB for dense weights,
    // recurrent state, KV and engine/runtime allocations. This is a margin,
    // not a claim that actual allocations cannot exceed it.
    reserve_mib=std::max<size_t>(reserve_mib,1536);
    if(reserve_mib > std::numeric_limits<size_t>::max()/mib-2048) return {0,0,0};
    const size_t keep=(reserve_mib+2048)*mib;
    if(free_bytes<=keep || free_bytes-keep<minimum_cache_bytes) return {0,0,0};
    const size_t budget=free_bytes-keep;
    const size_t shared=std::min<size_t>(23,(budget-6*expert_bytes)/shared_bytes);
    const size_t experts=std::min<size_t>(512,(budget-shared*shared_bytes)/expert_bytes);
    return {experts,shared,experts*expert_bytes+shared*shared_bytes};
}
}
