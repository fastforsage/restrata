#include "../poly-nemotron/attention.hpp"
#include <cassert>
#include <cmath>
#include <iostream>
#include <limits>
using restrata::nemotron::Attention;
static bool near(float a,float b) { return std::abs(a-b)<1e-6f*(1+std::abs(b)); }
int main() {
    Attention a(4,2,2,3);
    std::vector<float> q(8,0.f), k(4,0.f), v{1,2,10,20};
    auto first=a.step(q,k,v);
    assert((first==std::vector<float>{1,2,1,2,10,20,10,20}));
    auto saved=a;
    std::vector<float> secondv{3,4,30,40};
    auto second=a.step(q,k,secondv);
    assert((second==std::vector<float>{2,3,2,3,20,30,20,30}));
    assert(saved.step(q,k,secondv)==second);
    assert(a.position()==2);
    q[0]=std::numeric_limits<float>::quiet_NaN();
    try { a.step(q,k,v); assert(false); } catch(const std::invalid_argument&) {}
    assert(a.position()==2);
    a.reset(); assert(a.position()==0); q[0]=0;
    q[0]=std::sqrt(2.f); // first Q head prefers second key with score 1.
    a.step(q,k,v); k[0]=1.f;
    auto weighted=a.step(q,k,secondv);
    float p=std::exp(1.f)/(1.f+std::exp(1.f));
    assert(near(weighted[0],1.f+2.f*p));
    assert(near(weighted[1],2.f+2.f*p));
    assert(near(weighted[2],2.f)); // second head sees the same KV head, but zero query.
    assert(near(weighted[4],20.f)); // other KV group is independent.
    try { Attention bad(3,2,2,1); assert(false); } catch(const std::invalid_argument&) {}
    Attention actual(32,2,128,2);
    assert(actual.step(std::vector<float>(4096),std::vector<float>(256),std::vector<float>(256)).size()==4096);
    std::cout << "Nemotron synthetic causal GQA, grouping and reset: OK\n";
}
