// Host-only bounded LRU placement policy for future GPU-resident experts.
// No allocation, transfer or execution on GPU; not wired to the engine.
#pragma once
#include <algorithm>
#include <cstddef>
#include <stdexcept>
#include <utility>
#include <vector>

namespace restrata::nemotron {
struct ExpertKey {
    int layer, expert;
    bool operator==(const ExpertKey& b) const { return layer==b.layer && expert==b.expert; }
};
struct CachePick { ExpertKey key; size_t slot; bool upload; };

// One transaction at a time. begin() reserves the *entire* requested set:
// hits are pinned before victims are selected, so a miss cannot evict a hit
// that appears later in the request. finish(true) is allowed only after all
// uploads have successfully completed and their GPU stream has synchronized.
// finish(false) invalidates every entry because a partial copy could have
// overwritten any victim slot. The caller must block execution/use on error.
// This policy is single-threaded; device lifetime/identity, shared expert
// weights, byte buffers, async ordering and memory budgeting are external.
class ExpertCachePolicy {
    struct Entry { bool valid=false; ExpertKey key{0,0}; };
    std::vector<Entry> slots_, next_slots_;
    std::vector<size_t> order_, next_order_; // least to most recently used
    bool pending_=false;
    static size_t checked_capacity(size_t capacity) {
        if(capacity<1 || capacity>6656) throw std::invalid_argument("invalid expert cache capacity");
        return capacity;
    }
public:
    explicit ExpertCachePolicy(size_t capacity) : slots_(checked_capacity(capacity)), order_(capacity) {
        for(size_t i=0;i<capacity;++i) order_[i]=i;
    }
    size_t capacity() const { return slots_.size(); }
    bool pending() const { return pending_; }
    size_t resident() const {
        if(pending_) throw std::logic_error("expert transaction pending");
        size_t n=0; for(const auto& e:slots_) if(e.valid) ++n; return n;
    }
    std::vector<CachePick> begin(const std::vector<ExpertKey>& request) {
        if(pending_) throw std::logic_error("expert transaction pending");
        if(request.empty() || request.size()>slots_.size() || request.size()>128)
            throw std::invalid_argument("invalid expert request size");
        for(size_t i=0;i<request.size();++i) {
            const auto& k=request[i];
            if(k.layer<0 || k.layer>=52 || k.expert<0 || k.expert>=128)
                throw std::invalid_argument("invalid expert key");
            for(size_t j=0;j<i;++j) if(request[j]==k) throw std::invalid_argument("duplicate expert key");
        }
        auto work=slots_;
        auto lru=order_;
        std::vector<bool> reserved(slots_.size(),false);
        std::vector<CachePick> result; result.reserve(request.size());
        for(const auto& key:request)
            for(size_t i=0;i<work.size();++i) if(work[i].valid && work[i].key==key) reserved[i]=true;
        for(const auto& key:request) {
            size_t chosen=work.size(); bool upload=false;
            for(size_t i=0;i<work.size();++i) if(work[i].valid && work[i].key==key) { chosen=i; break; }
            if(chosen==work.size()) {
                for(size_t i:lru) if(!reserved[i] && !work[i].valid) { chosen=i; break; }
                if(chosen==work.size()) for(size_t i:lru) if(!reserved[i]) { chosen=i; break; }
                if(chosen==work.size()) throw std::logic_error("expert cache reservation invariant");
                work[chosen]={true,key}; upload=true;
            }
            reserved[chosen]=true;
            auto it=std::find(lru.begin(),lru.end(),chosen);
            if(it==lru.end()) throw std::logic_error("expert cache LRU invariant");
            lru.erase(it); lru.push_back(chosen);
            result.push_back({key,chosen,upload});
        }
        next_slots_=std::move(work); next_order_=std::move(lru); pending_=true;
        return result;
    }
    void finish(bool success) {
        if(!pending_) throw std::logic_error("no expert transaction");
        if(success) { slots_.swap(next_slots_); order_.swap(next_order_); }
        else for(auto& e:slots_) e.valid=false;
        next_slots_.clear(); next_order_.clear(); pending_=false;
    }
};
} // namespace restrata::nemotron
