// src/poly/lfm2moe.cpp - the layers of LFM2 with routed experts.  The reference for the math is llama.cpp's lfm2moe
// graph (src/models/lfm2.cpp, which lfm2moe.cpp builds on).
#include "granite.hpp"

#include "runtime.hpp"
#include "strata/poly/kernels.hpp"
#include "strata/kernels/native_mmvq.hpp"
#include "granite_kernels.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <vector>
#include <stdexcept>

namespace strata::poly {
namespace {

constexpr int kTaps = 3;   // what shortconv is written for; checked at load
constexpr float kMinWeightSum = 6.103515625e-5f;   // the floor ggml's MoE graph puts under the gate sum
constexpr size_t kScoreFloats = size_t(16) << 20;  // the attention's scores of the tokens it takes at a time
constexpr size_t kQ8WorkRows = 2048;               // the K or V blocks a q8 prompt batch dequantizes at a time

// llama.cpp's LLM_TENSOR_OUTPUT_NORM_LFM2: the output's norm is called token_embd_norm in these files
const Names kAlias[] = {
    {"output_norm.weight", {"token_embd_norm.weight", nullptr}},
};

// Optional diagnostic snapshots: disabled normally and do not enable --dump-layers,
// which changes the engine's routing path. Only single-token calls are supported.
void trace_granite(const char* stage, int layer, int64_t pos, const float* dev, int count, void* stream) {
    const char* enabled = std::getenv("RESTRATA_GRANITE_TRACE");
    if (!enabled || std::strcmp(enabled, "1") != 0) return;
    std::vector<float> v(size_t(count), 0.f);
    ck(cudaStreamSynchronize(cs(stream)), "Granite trace sync");
    ck(cudaMemcpy(v.data(), dev, size_t(count)*sizeof(float), cudaMemcpyDeviceToHost), "Granite trace copy");
    std::fprintf(stderr, "GRANITE_TRACE %lld %d %s", (long long)pos, layer, stage);
    for (float x : v) std::fprintf(stderr, " %.9g", x);
    std::fprintf(stderr, "\n");
}

}  // namespace

void Granite::begin_pass() {
    blocks_.assign(layers_.size(), Block{});
    n_conv_ = n_attn_ = 0;
}

void Granite::load_geometry() {
    check_tu_abi("granitehybrid");
    load_shape();
    auto find = [&](const char* key) { return meta_in(*gg_, key); };
    auto need = [](bool ok, const char* what) {
        if (!ok) throw std::runtime_error(std::string("Granite prototype: ") + what);
    };
    n_head_ = shape_i("attention.head_count");
    need(n_head_ > 0 && n_head_ <= 256 && n_embd_ % n_head_ == 0, "bad attention heads");
    head_dim_ = n_embd_ / n_head_;
    need(head_dim_ > 0 && head_dim_ <= 256 && head_dim_%32 == 0, "unsupported attention head dimension");
    const MetaValue* kv=find("attention.head_count_kv");
    need(kv && kv->type==MetaType::ARRAY && kv->items.size()==size_t(n_layer_), "need per-layer KV heads");
    kv_heads_.assign(n_layer_,0); n_kv_=0;
    for (int i=0;i<n_layer_;i++) {
        int k=int(kv->items[i].u);
        need(k>=0 && (!k || n_head_%k==0) && (!k || !n_kv_ || n_kv_==k), "unsupported per-layer KV heads");
        if(k) n_kv_=k;
        kv_heads_[i]=k;
    }
    need(n_kv_>0, "no attention layers");
    // The only GGUF whose complete header was inspected. Do not silently
    // generalize this experimental path to other Granite variants.
    need(n_layer_==40 && n_embd_==4096 && n_vocab_==100352 && n_head_==32 && n_kv_==8 &&
         n_expert_==72 && n_used_==10 && n_ff_exp_==768 && n_ff_shexp_==1536,
         "only the inspected Granite 4.0 H Small geometry is supported");
    for (int i=0;i<n_layer_;i++)
        need(kv_heads_[size_t(i)] == ((i==5 || i==15 || i==25 || i==35) ? 8 : 0),
             "unexpected attention layer pattern");
    auto rope=find("rope.scaling.finetuned");
    need(rope && rope->is_num() && !rope->u, "only explicitly disabled RoPE is supported");
    ssm_heads_=shape_i("ssm.time_step_rank"); ssm_inner_=shape_i("ssm.inner_size");
    ssm_state_=shape_i("ssm.state_size"); ssm_groups_=shape_i("ssm.group_count"); ssm_width_=shape_i("ssm.conv_kernel");
    need(ssm_heads_>0 && ssm_inner_>0 && ssm_state_>0 && ssm_groups_>0 && ssm_width_>0 &&
         ssm_inner_%ssm_heads_==0 && ssm_heads_%ssm_groups_==0 && ssm_inner_%ssm_groups_==0,
         "invalid Mamba2 geometry");
    need(ssm_heads_==128 && ssm_inner_==8192 && ssm_state_==128 && ssm_groups_==1 && ssm_width_==4,
         "only the inspected Granite Mamba2 geometry is supported");
    auto read_scale=[&](const char* k, float fallback) {
        auto* v=find(k); float out=v ? float(v->num()) : fallback;
        need(std::isfinite(out) && out>0.f, k); return out;
    };
    embed_scale_=read_scale("embedding_scale",1.f);
    residual_scale_=read_scale("residual_scale",1.f);
    logits_divisor_=read_scale("logit_scale",1.f);
    attention_scale_=read_scale("attention.scale",1.f/std::sqrt(float(head_dim_)));
    n_dense_=0; n_ff_=0;
    clamp_exp_.assign(size_t(n_layer_)+1,INFINITY); clamp_shexp_=clamp_exp_;
}


void Granite::load_layer(int il) {
    Layer& L=layers_[size_t(il)]; Block& B=blocks_[size_t(il)];
    auto f32=[&](const char* n,int64_t a,int64_t b=1) { return upload(tensor(il,n),blk(il,n),a,b,kF32); };
    auto mat=[&](const char* n,int64_t a,int64_t b) { return upload(tensor(il,n),blk(il,n),a,b,kAnyMat); };
    auto opt=[&](const char* n,int64_t size) { return tensor(il,n) ? f32(n,size) : Dev{}; };
    L.attn_norm=f32("attn_norm.weight",n_embd_); L.ffn_norm=f32("ffn_norm.weight",n_embd_);
    B.attn=kv_heads_[size_t(il)]>0; L.fixed=false;
    if(B.attn) {
        B.wq=mat("attn_q.weight",n_embd_,n_head_*head_dim_);
        B.wk=mat("attn_k.weight",n_embd_,n_kv_*head_dim_);
        B.wv=mat("attn_v.weight",n_embd_,n_kv_*head_dim_);
        B.wo=mat("attn_output.weight",n_head_*head_dim_,n_embd_);
        B.qb=opt("attn_q.bias",n_head_*head_dim_); B.kb=opt("attn_k.bias",n_kv_*head_dim_);
        B.vb=opt("attn_v.bias",n_kv_*head_dim_); B.ob=opt("attn_output.bias",n_embd_);
        ++n_attn_;
    } else {
        const int channels=ssm_inner_+2*ssm_groups_*ssm_state_;
        B.in_proj=mat("ssm_in.weight",n_embd_,ssm_inner_+channels+ssm_heads_);
        B.conv=f32("ssm_conv1d.weight",ssm_width_,channels);
        B.conv_bias=opt("ssm_conv1d.bias",channels);
        B.dt_bias=f32("ssm_dt.bias",ssm_heads_);
        B.ssm_a=f32("ssm_a",1,ssm_heads_); B.ssm_d=f32("ssm_d",1,ssm_heads_);
        B.ssm_norm=f32("ssm_norm.weight",ssm_inner_);
        B.wo=mat("ssm_out.weight",ssm_inner_,n_embd_); ++n_conv_;
    }
    load_moe(il,true);
}


size_t Granite::recurrent_floats() const {
    size_t channels=size_t(ssm_inner_)+2*size_t(ssm_groups_)*ssm_state_;
    return size_t(n_conv_)*(channels*(ssm_width_-1)+size_t(ssm_inner_)*ssm_state_);
}


int Granite::widest() const { return std::max(ssm_inner_, n_head_*head_dim_); }


// The attention layers' caches, and each convolution layer's two past inputs in state_.  Under --kv q8_0 a row is
// its codes and, in a second array, an fp16 scale a 32-value block (store_q8).
void Granite::alloc_caches() {
    size_t row=size_t(n_kv_)*head_dim_, channels=size_t(ssm_inner_)+2*size_t(ssm_groups_)*ssm_state_;
    float* st=state_;
    for(int il=0;il<(int)blocks_.size();il++) {
        Block& B=blocks_[size_t(il)]; if(!runs(il)) continue;
        if(B.attn) {
            B.keys=(uint16_t*)kv_alloc(row*sizeof(uint16_t),1); B.vals=(uint16_t*)kv_alloc(row*sizeof(uint16_t),1);
        } else {
            B.past=st; st+=channels*(ssm_width_-1); B.scan=st; st+=size_t(ssm_inner_)*ssm_state_;
        }
    }
    chunk_=(int)std::clamp<size_t>(kScoreFloats/(size_t(n_head_)*opt_.max_context),1,size_t(rows_));
}


// Per-token buffers hold rows_ tokens, row after row.
void Granite::assign_scratch() {
    const size_t n=size_t(rows_), heads=n*n_head_*head_dim_, kv=n*n_kv_*head_dim_;
    const size_t channels=size_t(ssm_inner_)+2*size_t(ssm_groups_)*ssm_state_;
    proj_=fbuf(n*(ssm_inner_+channels+ssm_heads_));
    ssm_xbc_=fbuf(channels); ssm_y_=fbuf(ssm_inner_); ssm_result_=fbuf(n*ssm_inner_);
    qraw_=fbuf(heads); kraw_=fbuf(kv); v_=fbuf(kv); att_=fbuf(heads);
    score_n_=std::max(size_t(chunk_)*n_head_*opt_.max_context,
        attend_split_floats(chunk_,n_head_,opt_.max_context,head_dim_));
    score_=fbuf(score_n_);
}


void Granite::save_layer(int il,int64_t,uint8_t* dst) {
    const Block& B=blocks_[size_t(il)]; if(!B.past) return;
    size_t channels=size_t(ssm_inner_)+2*size_t(ssm_groups_)*ssm_state_;
    size_t count=channels*(ssm_width_-1)+size_t(ssm_inner_)*ssm_state_;
    ck(cudaMemcpyAsync(dst+size_t(B.past-state_)*sizeof(float),B.past,count*sizeof(float),
       cudaMemcpyDeviceToHost,cs(st_)),"save Granite state");
}


// The attention layers' rows of the whole context.  Under --kv q8_0 a row is its codes and, in a second array, a
// scale every 32 of them; the two are saved one after the other on each side, as Flint's full layers' are.
size_t Granite::card_row_bytes() const {
    const size_t code_row = (size_t) n_kv_ * head_dim_ * (q8() ? 1 : sizeof(uint16_t));
    const size_t scale_row = q8() ? (size_t) n_kv_ * (head_dim_ / 32) * sizeof(uint16_t) : 0;
    return (size_t) n_attn_ * 2 * (code_row + scale_row);
}

void Granite::save_card_rows(int64_t first, int64_t n, uint8_t* dst) {
    if (first < 0 || n < 0 || first + n > opt_.max_context)
        throw std::logic_error("save_rows: the rows are outside the context");
    ck(cudaStreamSynchronize(cs(st_)), "save rows");
    const size_t code_row = (size_t) n_kv_ * head_dim_ * (q8() ? 1 : sizeof(uint16_t));
    const size_t scale_row = q8() ? (size_t) n_kv_ * (head_dim_ / 32) * sizeof(uint16_t) : 0;
    const size_t at_c = (size_t) first * code_row, at_s = (size_t) first * scale_row;
    const size_t n_c = (size_t) n * code_row, n_s = (size_t) n * scale_row;
    for (const Block& B : blocks_) {
        if (!B.attn || n == 0 || !(q8() ? B.k_codes != nullptr : B.keys != nullptr)) continue;
        if (q8()) {
            ck(cudaMemcpy(dst, (const uint8_t*) B.k_codes + at_c, n_c, cudaMemcpyDeviceToHost), "save rows");
            dst += n_c;
            ck(cudaMemcpy(dst, (const uint8_t*) B.k_scales + at_s, n_s, cudaMemcpyDeviceToHost), "save rows");
            dst += n_s;
            ck(cudaMemcpy(dst, (const uint8_t*) B.v_codes + at_c, n_c, cudaMemcpyDeviceToHost), "save rows");
            dst += n_c;
            ck(cudaMemcpy(dst, (const uint8_t*) B.v_scales + at_s, n_s, cudaMemcpyDeviceToHost), "save rows");
            dst += n_s;
            continue;
        }
        for (const uint16_t* cache : {B.keys, B.vals}) {
            ck(cudaMemcpy(dst, (const uint8_t*) cache + at_c, n_c, cudaMemcpyDeviceToHost), "save rows");
            dst += n_c;
        }
    }
}

void Granite::load_card_rows(const uint8_t* src, int64_t from, int64_t count, int64_t first, int64_t n) {
    if (from < 0 || first < from || n < 0 || first + n > from + count || first + n > opt_.max_context)
        throw std::logic_error("load_rows: the rows are outside what was saved");
    cover(first + n);
    ck(cudaStreamSynchronize(cs(st_)), "load rows");
    const size_t code_row = (size_t) n_kv_ * head_dim_ * (q8() ? 1 : sizeof(uint16_t));
    const size_t scale_row = q8() ? (size_t) n_kv_ * (head_dim_ / 32) * sizeof(uint16_t) : 0;
    const size_t at_c = (size_t) first * code_row, at_s = (size_t) first * scale_row;
    const size_t n_c = (size_t) n * code_row, n_s = (size_t) n * scale_row;
    const size_t sk_c = (size_t) (first - from) * code_row, sk_s = (size_t) (first - from) * scale_row;
    const size_t all_c = (size_t) count * code_row, all_s = (size_t) count * scale_row;
    for (const Block& B : blocks_) {
        if (!B.attn || n == 0 || !(q8() ? B.k_codes != nullptr : B.keys != nullptr)) continue;
        if (q8()) {
            ck(cudaMemcpy((uint8_t*) B.k_codes + at_c, src + sk_c, n_c, cudaMemcpyHostToDevice), "load rows");
            src += all_c;
            ck(cudaMemcpy((uint8_t*) B.k_scales + at_s, src + sk_s, n_s, cudaMemcpyHostToDevice), "load rows");
            src += all_s;
            ck(cudaMemcpy((uint8_t*) B.v_codes + at_c, src + sk_c, n_c, cudaMemcpyHostToDevice), "load rows");
            src += all_c;
            ck(cudaMemcpy((uint8_t*) B.v_scales + at_s, src + sk_s, n_s, cudaMemcpyHostToDevice), "load rows");
            src += all_s;
            continue;
        }
        for (uint16_t* cache : {B.keys, B.vals}) {
            ck(cudaMemcpy((uint8_t*) cache + at_c, src + sk_c, n_c, cudaMemcpyHostToDevice), "load rows");
            src += all_c;
        }
    }
}

// The gated short convolution: one projection gives B, C and x; C times the convolution of B * x goes through the
// output projection.
void Granite::conv(Block& B,int n) {
    const size_t channels=size_t(ssm_inner_)+2*size_t(ssm_groups_)*ssm_state_;
    const size_t projected=size_t(ssm_inner_)+channels+ssm_heads_;
    lin(B.in_proj,xn_,proj_,n,xq_);
    for(int i=0;i<n;i++) {
        trace_granite("mamba_proj",int(&B-blocks_.data()),pos_+i,proj_+size_t(i)*projected,int(projected),st_);
        const float* z=proj_+size_t(i)*projected;
        int rc=granite_mamba_step(ssm_heads_,ssm_inner_/ssm_heads_,ssm_groups_,ssm_state_,ssm_width_,
            z+ssm_inner_,z,z+ssm_inner_+channels,fp(B.conv),B.conv_bias.p ? fp(B.conv_bias) : nullptr,
            fp(B.dt_bias),fp(B.ssm_a),fp(B.ssm_d),fp(B.ssm_norm),rms_eps_,B.past,B.scan,
            ssm_xbc_,ssm_y_,ssm_result_+size_t(i)*ssm_inner_,st_);
        if(rc) throw std::runtime_error("Granite: Mamba kernel launch failed: "+std::to_string(rc));
        const int layer=int(&B-blocks_.data());
        trace_granite("mamba_conv",layer,pos_+i,ssm_xbc_,int(channels),st_);
        trace_granite("mamba2_y_add_d",layer,pos_+i,ssm_y_,ssm_inner_,st_);
        trace_granite("mamba_norm",layer,pos_+i,ssm_result_+size_t(i)*ssm_inner_,ssm_inner_,st_);
    }
    lin(B.wo,ssm_result_,ao_,n);
}


// The attention: queries and keys normed a head and turned by the position, the keys and values into the caches.
void Granite::attn(Block& B,int64_t pos,int n) {
    lin(B.wq,xn_,qraw_,n,xq_); lin(B.wk,xn_,kraw_,n,xq_); lin(B.wv,xn_,v_,n,xq_);
    if(B.qb.p) add_bias(fp(B.qb),qraw_,n_head_*head_dim_,n,st_);
    if(B.kb.p) add_bias(fp(B.kb),kraw_,n_kv_*head_dim_,n,st_);
    if(B.vb.p) add_bias(fp(B.vb),v_,n_kv_*head_dim_,n,st_);
    store_f16(kraw_,B.keys,n_kv_*head_dim_,pos,n,st_); store_f16(v_,B.vals,n_kv_*head_dim_,pos,n,st_);
    attend(qraw_,B.keys,B.vals,pos,n,score_,chunk_,att_,head_dim_,n_head_,n_kv_,attention_scale_,st_,
           0,0,false,nullptr,0,score_n_);
    lin(B.wo,att_,ao_,n); if(B.ob.p) add_bias(fp(B.ob),ao_,n_embd_,n,st_);
}


// step()'s rows, each of its own sequence: the products for all of them at once, and a row at a time the turn (it
// takes one position and counts on from it), the stored keys and values and the attention, in the row's sequence.
void Granite::attn_rows(Block&,int) { throw std::logic_error("Granite: batched sequences not supported"); }


// The recordings of an attention layer's head are numbered by the rows they are sized for.
int Granite::head_key(int,int) const { return 0; }


void Granite::dense_ffn(Block&,int,int) { throw std::logic_error("Granite: dense FFN not supported"); }


// A layer from its input to its router's copy (a dense layer: to its end).  A prompt batch's MoE (moe_rows) does
// its own routing.  A norm and its quantization are one launch, and so are the residual's sum and the next norm:
// a token's step is mostly small launches.
void Granite::layer_head(Layer& L,int il,int n) {
    Block& B=blocks_[size_t(il)]; int threads=sum_threads(n_embd_);
    kernels::native_add_rms_norm_q8_1(r_,nullptr,fp(L.attn_norm),xn_,xq_,n_embd_,n,rms_eps_,threads,st_);
    trace_granite("attn_norm",il,pos_,xn_,n_embd_,st_);
    if(B.attn) attn(B,pos_,n); else conv(B,n);
    trace_granite(B.attn ? "attn_out" : "mamba_out",il,pos_,ao_,n_embd_,st_);
    axpy(ao_,residual_scale_,r_,n*n_embd_,true,st_);
    trace_granite("ffn_inp",il,pos_,r_,n_embd_,st_);
    kernels::native_add_rms_norm_q8_1(r_,nullptr,fp(L.ffn_norm),xn_,xq_,n_embd_,n,rms_eps_,threads,st_);
    trace_granite("ffn_norm",il,pos_,xn_,n_embd_,st_);
    if(!batched(L,n)) moe_router(L,n);
}


void Granite::layer_tail(Layer&,int il,int n) {
    axpy(fo_,residual_scale_,r_,n*n_embd_,true,st_);
    trace_granite("l_out",il,pos_,r_,n_embd_,st_);
}


void Granite::output_rows(int first, int rows, float* h) {
    rms_norm(r_ + (size_t) first * n_embd_, fp(out_norm_), h, n_embd_, rows, rms_eps_, st_);
}

// What ggml's MoE graph does for this model: sigmoid gates, the n_used largest of gate + bias, and weights from
// the bare gates, made to sum to one.
void Granite::route(int,const float* logits,int32_t,int* ids,float* w,float* probs) const {
    float maxv=*std::max_element(logits,logits+n_expert_);
    for(int i=0;i<n_expert_;i++) probs[i]=std::exp(logits[i]-maxv);
    float sum=0;
    for(int k=0;k<n_used_;k++) {
        int best=int(std::max_element(probs,probs+n_expert_)-probs);
        ids[k]=best; w[k]=probs[best]; sum+=w[k]; probs[best]=-1.f;
    }
    sum=std::max(sum,6.103515625e-5f);
    for(int k=0;k<n_used_;k++) w[k]/=sum;
}


bool Granite::route_card(int,int n,int32_t* ids,float* w) {
    route_rows_card(n,0,1.f,nullptr,nullptr,true,0.f,ids,w); return true;
}


// No shared expert: the routed experts' sum starts from nothing.
void Granite::moe_shared(const Layer& L,int il,int n) {
    lin_pair(L.sh_gate,L.sh_up,xn_,g_,u_,n,xq_);
    swiglu_clamp(g_,u_,h_,n*n_ff_shexp_,clamp_shexp_[size_t(il)],st_);
    lin(L.sh_down,h_,fo_,n);
}


void Granite::finish_logits(float* logits,int rows) {
    if (granite_scale(logits,size_t(rows)*n_vocab_,1.f/logits_divisor_,st_))
        throw std::runtime_error("Granite: logits scale kernel launch failed");
}

}  // namespace strata::poly
