// Diagnostic native preflight for the observed Nemotron Lightning Q4_0 GGUF.
// Uses the engine's own GGUF reader, but is NOT hooked into engine dispatch.
#pragma once
#include "strata/artifact/gguf_reader.hpp"
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace restrata::nemotron {
enum class BlockKind { Mamba, Moe, Attention };
struct NativeLayout { std::array<BlockKind,52> blocks; size_t tensors; };

inline NativeLayout validate_layout(const strata::GgufFile& gg) {
    auto fail=[](const std::string& msg) { throw std::runtime_error("Nemotron layout: "+msg); };
    auto get=[&](const std::string& key)->const strata::MetaValue& {
        const auto* v=gg.get(key); if(!v) fail("missing metadata "+key); return *v;
    };
    auto uintv=[&](const strata::MetaValue& v, std::uint64_t expected, const std::string& key) {
        const bool integral=(v.type==strata::MetaType::U8 || v.type==strata::MetaType::I8 ||
                             v.type==strata::MetaType::U16 || v.type==strata::MetaType::I16 ||
                             v.type==strata::MetaType::U32 || v.type==strata::MetaType::I32 ||
                             v.type==strata::MetaType::U64 || v.type==strata::MetaType::I64);
        if(!integral || v.u!=expected) fail("invalid integer metadata "+key);
    };
    auto number=[&](const std::string& suffix, std::uint64_t expected) {
        const std::string key="nemotron_h_moe."+suffix; uintv(get(key),expected,key);
    };
    auto boolean=[&](const std::string& key, bool expected) {
        const auto& v=get(key);
        if(v.type!=strata::MetaType::BOOL || v.u!=static_cast<std::uint64_t>(expected)) fail("invalid boolean metadata "+key);
    };
    auto floating=[&](const std::string& suffix, double expected) {
        const auto key="nemotron_h_moe."+suffix; const auto& v=get(key);
        if((v.type!=strata::MetaType::F32 && v.type!=strata::MetaType::F64) ||
           !std::isfinite(v.f) || std::abs(v.f-expected)>1e-6*std::abs(expected)) fail("invalid float metadata "+key);
    };
    auto string_is=[&](const std::string& key, const std::string& value) {
        const auto& v=get(key); if(v.type!=strata::MetaType::STRING || v.s!=value) fail("invalid string metadata "+key);
    };
    string_is("general.architecture","nemotron_h_moe");
    for(const auto& kv : std::vector<std::pair<std::string,std::uint64_t>>{
        {"block_count",52},{"embedding_length",2688},{"context_length",262144},
        {"attention.head_count",32},{"attention.key_length",128},{"attention.value_length",128},
        {"expert_count",128},{"expert_used_count",6},{"expert_group_count",1},{"expert_group_used_count",1},
        {"expert_shared_count",1},{"expert_feed_forward_length",1856},{"expert_shared_feed_forward_length",3712},
        {"ssm.conv_kernel",4},{"ssm.group_count",8},{"ssm.inner_size",4096},{"ssm.state_size",128},
        {"ssm.time_step_rank",64},{"vocab_size",131072},{"rope.dimension_count",84}}) number(kv.first,kv.second);
    boolean("nemotron_h_moe.expert_weights_norm",true);
    boolean("nemotron_h_moe.rope.scaling.finetuned",false);
    boolean("tokenizer.ggml.add_bos_token",false); boolean("tokenizer.ggml.add_eos_token",false);
    floating("expert_weights_scale",2.5); floating("attention.layer_norm_rms_epsilon",1e-5);
    floating("attention.layer_norm_epsilon",1e-5); floating("rope.freq_base",10000.0);
    string_is("tokenizer.ggml.model","gpt2"); string_is("tokenizer.ggml.pre","pixtral");
    uintv(get("tokenizer.ggml.bos_token_id"),1,"tokenizer.ggml.bos_token_id");
    uintv(get("tokenizer.ggml.eos_token_id"),11,"tokenizer.ggml.eos_token_id");
    const auto& tpl=get("tokenizer.chat_template");
    if(tpl.type!=strata::MetaType::STRING || tpl.s.empty()) fail("missing chat template");

    const std::array<int,6> attn{5,12,19,26,33,42};
    const std::array<int,23> moe{1,3,6,8,10,13,15,17,20,22,24,27,29,31,34,36,38,40,43,45,47,49,51};
    const auto& kv=get("nemotron_h_moe.attention.head_count_kv");
    const auto& ff=get("nemotron_h_moe.feed_forward_length");
    if(kv.type!=strata::MetaType::ARRAY || ff.type!=strata::MetaType::ARRAY ||
       kv.count!=52 || ff.count!=52 || kv.items.size()!=52 || ff.items.size()!=52) fail("bad layer arrays");
    NativeLayout result{}; result.tensors=gg.tensors().size();
    for(int i=0;i<52;i++) {
        const bool a=std::find(attn.begin(),attn.end(),i)!=attn.end();
        const bool m=std::find(moe.begin(),moe.end(),i)!=moe.end();
        uintv(kv.items[i],a?2:0,"attention.head_count_kv");
        uintv(ff.items[i],m?1856:0,"feed_forward_length");
        result.blocks[i]=a ? BlockKind::Attention : m ? BlockKind::Moe : BlockKind::Mamba;
    }
    std::set<std::string> used;
    auto tensor=[&](const std::string& name, std::initializer_list<std::uint64_t> shape, std::uint32_t type) {
        const auto* t=gg.find(name);
        if(!t || t->shape!=std::vector<std::uint64_t>(shape) || t->type!=type) fail("missing or invalid tensor "+name);
        used.insert(name);
    };
    tensor("output.weight",{2688,131072},8); tensor("token_embd.weight",{2688,131072},8);
    tensor("output_norm.weight",{2688},0);
    for(int i=0;i<52;i++) {
        const auto p="blk."+std::to_string(i)+".";
        tensor(p+"attn_norm.weight",{2688},0);
        if(result.blocks[i]==BlockKind::Mamba) {
            tensor(p+"ssm_a",{1,64},0); tensor(p+"ssm_d",{1,64},0);
            tensor(p+"ssm_conv1d.bias",{6144},0); tensor(p+"ssm_conv1d.weight",{4,6144},0);
            tensor(p+"ssm_dt.bias",{64},0); tensor(p+"ssm_in.weight",{2688,10304},8);
            tensor(p+"ssm_norm.weight",{512,8},0); tensor(p+"ssm_out.weight",{4096,2688},8);
        } else if(result.blocks[i]==BlockKind::Attention) {
            tensor(p+"attn_q.weight",{2688,4096},8); tensor(p+"attn_k.weight",{2688,256},8);
            tensor(p+"attn_v.weight",{2688,256},8); tensor(p+"attn_output.weight",{4096,2688},8);
        } else {
            tensor(p+"exp_probs_b.bias",{128},0); tensor(p+"ffn_gate_inp.weight",{2688,128},0);
            tensor(p+"ffn_up_exps.weight",{2688,1856,128},2); tensor(p+"ffn_down_exps.weight",{1856,2688,128},2);
            tensor(p+"ffn_up_shexp.weight",{2688,3712},8); tensor(p+"ffn_down_shexp.weight",{3712,2688},8);
        }
    }
    if(used.size()!=gg.tensors().size()) fail("unsupported extra tensors");
    const auto alignment=gg.alignment(), start=gg.data_start(), file_size=gg.file_size();
    if(!alignment || alignment%8 || start%alignment || start>file_size) fail("invalid data section alignment");
    struct Extent { std::uint64_t begin, end; std::string name; };
    std::vector<Extent> extents;
    for(const auto& t:gg.tensors()) {
        const std::uint64_t block=t.type==0?1:32, bsize=t.type==0?4:t.type==2?18:34;
        if(t.shape.empty() || t.shape[0]%block || t.offset%alignment) fail("invalid tensor alignment "+t.name);
        std::uint64_t length=t.shape[0]/block*bsize;
        for(size_t i=1;i<t.shape.size();i++) {
            if(!t.shape[i] || length>std::numeric_limits<std::uint64_t>::max()/t.shape[i]) fail("invalid tensor extent "+t.name);
            length*=t.shape[i];
        }
        if(t.offset>file_size-start || length>file_size-start-t.offset) fail("tensor extends past EOF "+t.name);
        extents.push_back({t.offset,t.offset+length,t.name});
    }
    std::sort(extents.begin(),extents.end(),[](const Extent& a,const Extent& b){return a.begin<b.begin;});
    for(size_t i=1;i<extents.size();i++) if(extents[i-1].end>extents[i].begin) fail("overlapping tensors");
    return result;
}
} // namespace restrata::nemotron
