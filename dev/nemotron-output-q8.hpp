// CPU-oracle diagnostic: emulate Q8_0 activation storage for the output
// matmul only. This is not used by the engine and is not a GPU parity claim.
#pragma once
#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <vector>
inline void nemotron_output_q8(std::vector<float>& v) {
    if(v.size()%32) throw std::invalid_argument("Q8_0 activation width");
    for(size_t b=0;b<v.size();b+=32) {
        float max=0.f;
        for(size_t j=0;j<32;++j) {
            if(!std::isfinite(v[b+j])) throw std::invalid_argument("Q8_0 nonfinite activation");
            max=std::max(max,std::abs(v[b+j]));
        }
        const float d=max/127.f, id=d ? 1.f/d : 0.f;
        const float stored=static_cast<float>(static_cast<_Float16>(d));
        for(size_t j=0;j<32;++j) v[b+j]=std::round(v[b+j]*id)*stored;
    }
}
