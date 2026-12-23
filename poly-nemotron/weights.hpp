// Diagnostic zero-copy views into the native GGUF reader. Not a production
// loader: file must remain unchanged, and this does not authenticate payloads.
#pragma once
#include "layout.hpp"
#include <cstring>
#include <limits>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

namespace restrata::nemotron {
struct RowView { const std::uint8_t* data; size_t bytes; };
class WeightsView {
    strata::GgufFile file_;
    NativeLayout layout_;
    std::unordered_map<std::string,const strata::TensorInfo*> tensors_;
    const strata::TensorInfo& tensor(const std::string& name) const {
        const auto it=tensors_.find(name);
        if(it==tensors_.end()) throw std::runtime_error("Nemotron weights: unknown tensor "+name);
        return *it->second;
    }
public:
    explicit WeightsView(const std::string& path) : file_(path), layout_(validate_layout(file_)) {
        tensors_.reserve(file_.tensors().size());
        for(const auto& t:file_.tensors())
            if(!tensors_.emplace(t.name,&t).second) throw std::runtime_error("Nemotron weights: duplicate tensor "+t.name);
    }
    // Views become invalid when this object is destroyed. As with the upstream
    // mmap reader, modifying/truncating the file concurrently is unsafe.
    const NativeLayout& layout() const { return layout_; }
    RowView row(const std::string& name, size_t index, int expert=-1) const {
        const auto& t=tensor(name);
        if(t.shape.size()!=2 && t.shape.size()!=3) throw std::runtime_error("Nemotron weights: not a matrix");
        if(index>=t.shape[1]) throw std::runtime_error("Nemotron weights: row out of range");
        size_t logical=index;
        if(t.shape.size()==3) {
            if(expert<0 || static_cast<std::uint64_t>(expert)>=t.shape[2])
                throw std::runtime_error("Nemotron weights: expert out of range or missing");
            logical+=static_cast<size_t>(expert)*static_cast<size_t>(t.shape[1]);
        } else if(expert!=-1) throw std::runtime_error("Nemotron weights: unexpected expert index");
        const size_t block=t.type==0?1:32, bytes=t.type==0?4:t.type==2?18:34;
        const size_t stride=static_cast<size_t>(t.shape[0]/block)*bytes;
        return {file_.tensor_data(t)+logical*stride,stride};
    }
    // Contiguous full matrix or one expert slice, intended for diagnostic
    // staging. It shares the same lifetime and immutable-file requirement as
    // row(). Shape and extents have already passed strict layout validation.
    RowView matrix(const std::string& name, int expert=-1) const {
        const auto& t=tensor(name);
        const auto first=row(name,0,expert);
        const size_t rows=static_cast<size_t>(t.shape[1]);
        if(rows>std::numeric_limits<size_t>::max()/first.bytes) throw std::runtime_error("Nemotron weights: matrix size overflow");
        return {first.data,rows*first.bytes};
    }
    // Read only bounded small F32 tensors, preserving GGUF storage order.
    std::vector<float> f32(const std::string& name) const {
        const auto& t=tensor(name);
        if(t.type!=0) throw std::runtime_error("Nemotron weights: expected F32");
        std::uint64_t n=1; for(auto dim:t.shape) n*=dim; // validated exact dimensions
        if(n>262144) throw std::runtime_error("Nemotron weights: F32 tensor too large");
        std::vector<float> out(static_cast<size_t>(n));
        const auto* p=file_.tensor_data(t);
        static_assert(sizeof(float)==4,"GGUF F32 requires 32-bit float");
        for(size_t i=0;i<out.size();i++) {
            const auto* b=p+i*4;
            const std::uint32_t bits=std::uint32_t(b[0]) | (std::uint32_t(b[1])<<8) |
                                     (std::uint32_t(b[2])<<16) | (std::uint32_t(b[3])<<24);
            std::memcpy(&out[i],&bits,sizeof(bits));
        }
        return out;
    }
};
} // namespace restrata::nemotron
