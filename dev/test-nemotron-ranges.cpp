#include "../poly-nemotron/ranges.hpp"
#include <cassert>
#include <cstdint>
#include <limits>
#include <stdexcept>
using namespace restrata::nemotron;
template<typename F> void rejected(F f) {
    bool bad=false; try { f(); } catch(const std::logic_error&) { bad=true; }
    assert(bad);
}
int main() {
    constexpr int64_t max=std::numeric_limits<int64_t>::max();
    validate_saved_rows(0,0,0); validate_saved_rows(max,0,max);
    validate_saved_rows(2,3,5);
    validate_restored_rows(2,3,2,3,5); validate_restored_rows(2,3,5,0,5);
    validate_restored_rows(max,0,max,0,max);
    for(int64_t i : {int64_t(-1),int64_t(6),max}) {
        rejected([&]{validate_saved_rows(i,1,5);});
        rejected([&]{validate_saved_rows(0,i,5);});
        rejected([&]{validate_restored_rows(i,1,0,1,5);});
        rejected([&]{validate_restored_rows(0,i,0,1,5);});
        rejected([&]{validate_restored_rows(0,5,i,1,5);});
        rejected([&]{validate_restored_rows(0,5,0,i,5);});
    }
    rejected([]{validate_saved_rows(1,1,1);});
    rejected([]{validate_restored_rows(1,2,0,1,5);});
    rejected([]{validate_restored_rows(1,2,2,2,5);});
    rejected([]{validate_restored_rows(1,2,0,0,-1);});
}
