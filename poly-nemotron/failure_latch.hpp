// Failure latch for the disabled single-sequence Nemotron draft. A failed
// layer may already have updated recurrent/KV state. This is NOT rollback.
#pragma once
#include <stdexcept>
#include <utility>
namespace restrata::nemotron {
class FailureLatch {
    bool failed_=false;
public:
    bool failed() const noexcept { return failed_; }
    template<class F> void run(F&& fn) {
        if(failed_) throw std::runtime_error("Nemotron draft: a layer failed; unload the model before retrying");
        try { std::forward<F>(fn)(); }
        catch(...) { failed_=true; throw; }
    }
};
}
