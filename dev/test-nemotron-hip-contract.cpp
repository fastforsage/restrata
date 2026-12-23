// Host-side rejection tests through the HIP shim. No valid kernel is launched.
#include "../engine-reference/nemotron_moe_hip.hpp"
#include <cassert>
#include <limits>
using namespace restrata::nemotron_hip;
int main() {
    float f=0.f; std::uint8_t b=0;
    ExpertView e{&b,&b,1.f};
    auto call=[&](int embedding,int hidden,int shared,int selected,const ExpertView* experts) {
        return selected_moe(&f,&f,embedding,hidden,shared,&b,&b,experts,selected,&f,&f,&f,nullptr);
    };
    assert(matvec(nullptr,&f,&f,1,32,true,false,nullptr)==hipErrorInvalidValue);
    assert(matvec(&b,&f,&f,0,32,true,false,nullptr)==hipErrorInvalidValue);
    assert(matvec(&b,&f,&f,1,31,true,false,nullptr)==hipErrorInvalidValue);
    assert(matvec(&b,&f,&f,262145,32,true,false,nullptr)==hipErrorInvalidValue);
    assert(call(0,32,32,1,&e)==hipErrorInvalidValue);
    assert(call(33,32,32,1,&e)==hipErrorInvalidValue);
    assert(call(32,65568,32,1,&e)==hipErrorInvalidValue);
    assert(call(32,32,31,1,&e)==hipErrorInvalidValue);
    assert(call(32,32,32,0,&e)==hipErrorInvalidValue);
    assert(call(32,32,32,129,&e)==hipErrorInvalidValue);
    assert(call(32,32,32,1,nullptr)==hipErrorInvalidValue);
    e.up=nullptr; assert(call(32,32,32,1,&e)==hipErrorInvalidValue); e.up=&b;
    e.down=nullptr; assert(call(32,32,32,1,&e)==hipErrorInvalidValue); e.down=&b;
    e.weight=-1; assert(call(32,32,32,1,&e)==hipErrorInvalidValue);
    e.weight=std::numeric_limits<float>::quiet_NaN(); assert(call(32,32,32,1,&e)==hipErrorInvalidValue);
    e.weight=std::numeric_limits<float>::infinity(); assert(call(32,32,32,1,&e)==hipErrorInvalidValue);
}
