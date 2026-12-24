#include "../engine-reference/nemotron_cache_budget.hpp"
#include <cassert>
#include <limits>
using namespace restrata::nemotron;
int main() {
    constexpr size_t MiB=size_t(1)<<20;
    assert(size_cache(818*MiB,1536).experts==0);
    assert(size_cache(3584*MiB+minimum_cache_bytes-1,1536).experts==0);
    auto min=size_cache(3584*MiB+minimum_cache_bytes,1536);
    assert(min.experts==6 && min.shared==1 && min.bytes==minimum_cache_bytes);
    auto full=size_cache(14590*MiB,1536);
    assert(full.experts==512 && full.shared==23 && full.bytes==3361290240ULL);
    auto limited=size_cache(4000*MiB,1536);
    assert(limited.experts>=6 && limited.shared>=1 && limited.shared<=23 && limited.experts<=512);
    assert(limited.bytes<=416*MiB);
    assert(size_cache(14590*MiB,std::numeric_limits<size_t>::max()).experts==0);
}
