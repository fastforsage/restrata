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
    // Simulate an asynchronous kernel whose error is discovered at the
    // in-latch stream synchronization, after state was already modified.
    restrata::nemotron::FailureLatch delayed;
    int delayed_state=0;
    bool sync_error=false;
    try { delayed.run([&] { ++delayed_state; throw std::logic_error("stream sync error"); }); }
    catch(const std::logic_error&) { sync_error=true; }
    assert(sync_error && delayed.failed() && delayed_state==1);
    refused=false;
    try { delayed.run([&] { ++delayed_state; }); } catch(const std::runtime_error&) { refused=true; }
    assert(refused && delayed_state==1);
    restrata::nemotron::FailureLatch fresh;
    fresh.run([&] { ++state; });
    assert(state==3 && !fresh.failed());
}
