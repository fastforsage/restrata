// Host-only placement simulation; no GPU memory, copy, synchronization or engine.
#include "../engine-reference/nemotron_expert_cache.hpp"
#include <algorithm>
#include <cassert>
#include <random>
#include <stdexcept>
#include <vector>
using namespace restrata::nemotron;
template<class F> void fails(F f) { bool caught=false; try { f(); } catch(const std::exception&) { caught=true; } assert(caught); }
int main() {
    fails([]{ ExpertCachePolicy c(0); });
    fails([]{ ExpertCachePolicy c(6657); });
    ExpertCachePolicy c(6);
    fails([&]{c.begin({});}); fails([&]{c.begin({{52,0}});});
    fails([&]{c.begin({{1,-1}});}); fails([&]{c.begin({{1,2},{1,2}});});
    fails([&]{c.finish(true);});
    std::vector<ExpertKey> initial; for(int i=0;i<6;++i) initial.push_back({1,i});
    auto a=c.begin(initial); assert(c.pending());
    for(const auto& p:a) assert(p.upload);
    fails([&]{c.resident();}); fails([&]{c.begin(initial);});
    c.finish(true); assert(c.resident()==6);
    // A new key precedes an old hit: it must not evict that later hit.
    auto b=c.begin({{1,6},{1,0},{1,1},{1,2},{1,3},{1,4}});
    assert(b[0].upload); for(size_t i=1;i<b.size();++i) assert(!b[i].upload);
    c.finish(true);
    auto d=c.begin({{1,6},{1,0}}); for(auto p:d) assert(!p.upload); c.finish(false);
    assert(c.resident()==0);
    auto again=c.begin(initial); for(auto p:again) assert(p.upload); c.finish(true);

    // Synthetic worst case: 23 layers revisit exactly six fixed experts in
    // the same order each token. The actual prototype's six-slot global cache
    // and a 128-slot cache thrash at reuse distance 138; 138 slots retain this
    // fixed selection. This is not a model benchmark or real routing trace.
    for(size_t capacity:{size_t(6),size_t(128),size_t(138)}) {
        ExpertCachePolicy cyclic(capacity);
        int uploads[2]={0,0};
        for(int token=0;token<2;++token) for(int layer=0;layer<23;++layer) {
            std::vector<ExpertKey> keys;
            for(int expert=0;expert<6;++expert) keys.push_back({layer,expert});
            for(const auto& p:cyclic.begin(keys)) if(p.upload) ++uploads[token];
            cyclic.finish(true);
        }
        assert(uploads[0]==138 && uploads[1]==(capacity<138?138:0));
    }

    // Independently model each device slot, including failed partial uploads.
    ExpertCachePolicy random_cache(9);
    struct Slot { bool valid=false; ExpertKey key{0,0}; };
    std::vector<Slot> device(9);
    std::mt19937 rng(71324);
    for(int round=0;round<3000;++round) {
        std::vector<ExpertKey> keys;
        while(keys.size()<6) {
            ExpertKey key{int(rng()%3),int(rng()%12)};
            if(std::find(keys.begin(),keys.end(),key)==keys.end()) keys.push_back(key);
        }
        auto plan=random_cache.begin(keys);
        std::vector<bool> used(9,false);
        bool success=(rng()%19)!=0;
        for(size_t i=0;i<plan.size();++i) {
            const auto& p=plan[i]; assert(p.key==keys[i] && p.slot<9 && !used[p.slot]); used[p.slot]=true;
            if(p.upload) device[p.slot]={true,p.key};
            else assert(device[p.slot].valid && device[p.slot].key==p.key);
            if(!success && i==2) break; // a device copy failed after partial mutation
        }
        random_cache.finish(success);
        if(!success) { for(auto& e:device) e.valid=false; assert(random_cache.resident()==0); }
        else for(const auto& p:plan) assert(device[p.slot].valid && device[p.slot].key==p.key);
    }
}
