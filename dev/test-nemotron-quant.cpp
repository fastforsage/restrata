#include "../poly-nemotron/quant_moe.hpp"
#include <cassert>
#include <cmath>
#include <iostream>
using namespace restrata::nemotron;
int main() {
    assert(f16(0,0x3c)==1.f && f16(0,0xbc)==-1.f);
    assert(f16(1,0)==std::ldexp(1.f,-24) && std::isinf(f16(0,0x7c)) && std::isnan(f16(1,0x7c)));
    std::vector<std::uint8_t> q4(36,0x88), q8(68,0);
    q4[0]=q4[18]=0; q4[1]=q4[19]=0x3c; q4[2]=0xf0; q4[20]=0x1f;
    q8[0]=q8[34]=0; q8[1]=q8[35]=0x3c; q8[2]=255; q8[3]=127; q8[36]=128;
    std::vector<float> x(64,1.f);
    assert(q4_dot(q4.data(),x.data(),x.size())==-8.f+7.f+7.f-7.f);
    assert(q8_dot(q8.data(),x.data(),x.size())==-1.f+127.f-128.f);
    auto m=matvec(q4,x,1,true); assert(m[0]==-1.f);
    auto selected=route({0.f,float(std::log(3.0)),-3.f},{0.4f,0.f,0.f},2);
    assert(selected[0].index==0 && selected[1].index==1);
    assert(std::abs(selected[0].weight-1.f)<1e-6f && std::abs(selected[1].weight-1.5f)<1e-6f);
    auto v=std::vector<float>{-2.f,0.f,3.f}; relu_squared(v); assert(v[0]==0 && v[1]==0 && v[2]==9);
    try { route({0,0},{0,0},1); assert(false); } catch (const std::invalid_argument&) {}
    // Live path follows the pinned ggml CPU sort implementation on ties;
    // other ggml backends are not guaranteed to choose the same expert.
    std::vector<float> tied(128,0.f), bias(128,0.f);
    std::vector<size_t> order(128); for(size_t i=0;i<order.size();++i) order[i]=i;
    std::sort(order.begin(),order.end(),[](size_t,size_t){ return false; });
    auto live=route(tied,bias,6,2.5f,true);
    for(size_t i=0;i<6;++i) { assert(live[i].index==order[i]); assert(std::isfinite(live[i].weight)); }
    try { matvec(q4,x,2,true); assert(false); } catch (const std::invalid_argument&) {}
    // All-one Q4/Q8 weights: after ReLU², routed output = 32^3 per expert,
    // shared output = 32^3. One selected route is weighted by 2.5, not shared.
    auto make_q4=[](size_t rows,size_t cols) {
        std::vector<std::uint8_t> q(rows*(cols/32)*18,0x99);
        for(size_t i=0;i<q.size();i+=18) { q[i]=0; q[i+1]=0x3c; }
        return q;
    };
    auto make_q8=[](size_t rows,size_t cols) {
        std::vector<std::uint8_t> q(rows*(cols/32)*34,1);
        for(size_t i=0;i<q.size();i+=34) { q[i]=0; q[i+1]=0x3c; }
        return q;
    };
    Expert e{make_q4(32,32),make_q4(32,32)};
    Expert sh{make_q8(32,32),make_q8(32,32)};
    std::vector<float> input(32,1.f), router(64,0.f);
    router[32]=1.f; // second expert wins
    auto y=moe(input,router,{0.f,0.f},{e,e},sh,32,32,1);
    for(float value:y) assert(std::abs(value-114688.f)<0.01f);
    try { moe(input,router,{0.f,0.f},{e,e},sh,31,32,1); assert(false); } catch (const std::invalid_argument&) {}
    std::cout << "Nemotron synthetic Q4_0/Q8_0 and router checks: OK\n";
}
