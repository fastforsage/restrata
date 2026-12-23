#include "../poly-nemotron/failure_latch.hpp"
#include <cassert>
#include <stdexcept>
int main() {
    restrata::nemotron::FailureLatch latch;
    int state=0;
    latch.run([&] { ++state; });
    assert(state==1 && !latch.failed());
    bool original=false;
    try { latch.run([&] { ++state; throw std::logic_error("layer error"); }); }
    catch(const std::logic_error&) { original=true; }
    assert(original && state==2 && latch.failed()); // failure is not a rollback
    bool refused=false;
    try { latch.run([&] { ++state; }); } catch(const std::runtime_error&) { refused=true; }
    assert(refused && state==2);
    restrata::nemotron::FailureLatch fresh;
    fresh.run([&] { ++state; });
    assert(state==3 && !fresh.failed());
}
