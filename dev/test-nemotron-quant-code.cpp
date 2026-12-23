// The host/device byte decoder, exercised on host with the HIP syntax shim.
// Does not execute matvec, GPU code or FP16 conversion.
#include "../engine-reference/nemotron_moe_hip.hpp"
#include "../poly-nemotron/quant_moe.hpp"
#include <cassert>
#include <cmath>
#include <cstdint>
#include <limits>
int main() {
    using restrata::nemotron_hip::quant_code;
    using restrata::nemotron_hip::relu_squared;
    assert(relu_squared(-3.f)==0.f && relu_squared(2.f)==4.f);
    assert(std::isnan(relu_squared(std::numeric_limits<float>::quiet_NaN())));
    assert(std::isinf(relu_squared(std::numeric_limits<float>::infinity())));
    assert(relu_squared(-std::numeric_limits<float>::infinity())==0.f);
    std::uint8_t block[34]{};
    block[0]=0; block[1]=0x3c; // scale = 1
    float input[32]; for(int j=0;j<32;++j) input[j]=float(j-13)*0.125f;
    for(int v=0;v<256;++v) {
        for(int j=0;j<32;++j) block[2+j]=std::uint8_t(v);
        float sum8=0, sum4=0;
        for(int j=0;j<32;++j) {
            assert(quant_code(block,j,false)==(v<128?v:v-256));
            assert(quant_code(block,j,true)==(j<16?(v&15)-8:(v>>4)-8));
            sum8+=quant_code(block,j,false)*input[j];
            sum4+=quant_code(block,j,true)*input[j];
        }
        assert(std::abs(sum8-restrata::nemotron::q8_dot(block,input,32))<1e-5f);
        assert(std::abs(sum4-restrata::nemotron::q4_dot(block,input,32))<1e-5f);
    }
}
