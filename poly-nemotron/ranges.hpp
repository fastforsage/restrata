// Checked row ranges for the disabled Nemotron draft's KV snapshots.
#pragma once
#include <cstdint>
#include <stdexcept>
namespace restrata::nemotron {
inline void validate_saved_rows(int64_t first,int64_t count,int64_t limit) {
    if(limit<0 || first<0 || count<0 || first>limit || count>limit-first)
        throw std::logic_error("Nemotron: saved rows outside context");
}
inline void validate_restored_rows(int64_t from,int64_t count,int64_t first,int64_t n,int64_t limit) {
    validate_saved_rows(from,count,limit);
    // from+count is safe after validation, and first-from after first>=from.
    if(first<from || first>from+count || n<0 || n>from+count-first)
        throw std::logic_error("Nemotron: rows outside saved range");
}
} // namespace restrata::nemotron
