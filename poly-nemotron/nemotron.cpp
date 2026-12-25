// Incomplete Nemotron-H draft based on experimental Granite plumbing.
// Experimental prototype; registration requires an explicit per-model opt-in.
#include "nemotron.hpp"
#include "nemotron_ref/stream_moe.hpp"
#include "nemotron_ref/ranges.hpp"

#include "runtime.hpp"
#include "strata/poly/kernels.hpp"
#include "strata/kernels/native_mmvq.hpp"
#include "granite_kernels.hpp"
#include "nemotron_gpu.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <vector>
#include <stdexcept>

namespace strata::poly {
namespace {

constexpr size_t kScoreFloats = size_t(16) << 20;  // the attention's scores of the tokens it takes at a time

}  // namespace

Nemotron::~Nemotron() { nemotron_gpu_destroy(moe_runner_); }

void Nemotron::begin_pass() {
    blocks_.assign(layers_.size(), Block{});
    n_conv_ = n_attn_ = 0;
}

void Nemotron::load_geometry() {
    const char* enabled = std::getenv("RESTRATA_EXPERIMENTAL_NEMOTRON");
    if (!enabled || std::strcmp(enabled, "1") != 0)
        throw std::runtime_error("Nemotron adapter is an unvalidated development draft; explicit opt-in required");
    if (moe_runner_) throw std::logic_error("Nemotron draft: engine reload is not supported");
    check_tu_abi("nemotron_h_moe");
    if(!opt_.shards.empty() || !opt_.layer_split.empty() || opt_.batch!=0 || opt_.graphs ||
       opt_.window!=1 || opt_.prompt_batch!=1 || opt_.draft || !opt_.draft_model.empty() ||
       opt_.partial_window!=0 || opt_.kv_format!=KvFmt::kFp16 || opt_.defer_rank>=0 ||
       opt_.route_top!=0 || opt_.tail_skip!=0 || opt_.skip_weight!=0 || opt_.cache_bias!=0 ||
       opt_.consensus_bias!=0 || opt_.prefill_cache_bias!=0 || opt_.prefill_skip_weight>0 ||
       opt_.basinkv || opt_.kv_resident!=0 || opt_.kv_block_cache!=0 || opt_.kv_stage_above!=0 ||
       opt_.vram_pool || opt_.all_logits || opt_.max_context<16 || opt_.max_context>8192)
        throw std::runtime_error("Nemotron draft requires one token, context 16..8192, fp16 KV, "
                                 "no graph, split, draft, KV offload/pool, all-logits or expert pruning");
    weights_=std::make_unique<restrata::nemotron::WeightsView>(opt_.model);
    load_shape(); // validated header narrows this path to the one inspected GGUF
    n_head_=32; n_kv_=2; head_dim_=128;
    ssm_heads_=64; ssm_inner_=4096; ssm_state_=128; ssm_groups_=8; ssm_width_=4;
    attention_scale_=1.f/std::sqrt(float(head_dim_));
    n_dense_=0; n_ff_=0;
    clamp_exp_.assign(size_t(n_layer_)+1,INFINITY); clamp_shexp_=clamp_exp_;
    // Reserve the prototype's allocations before generic engine memory sizing.
    // This still needs GPU-side verification; it is not arena accounting.
    const int error=nemotron_gpu_create(*weights_,&moe_runner_,size_t(std::max(opt_.vram_reserve_mib,0)));
    if(error) ck(static_cast<cudaError_t>(error),"Nemotron MoE allocate");
}


void Nemotron::load_layer(int il) {
    Layer& L=layers_[size_t(il)]; Block& B=blocks_[size_t(il)];
    auto f32=[&](const char* n,int64_t a,int64_t b=1) { return upload(tensor(il,n),blk(il,n),a,b,kF32); };
    auto mat=[&](const char* n,int64_t a,int64_t b) { return upload(tensor(il,n),blk(il,n),a,b,kAnyMat); };
    L.attn_norm=f32("attn_norm.weight",n_embd_);
    const auto kind=weights_->layout().blocks[size_t(il)];
    B.attn=kind==restrata::nemotron::BlockKind::Attention;
    B.moe=kind==restrata::nemotron::BlockKind::Moe;
    L.fixed=false;
    // Do not set L.moe: the generic engine's MoE assumes three matrices and
    // SwiGLU. Nemotron's two-matrix ReLU² branch runs entirely in layer_head.
    if(B.moe) return;
    if(B.attn) {
        B.wq=mat("attn_q.weight",n_embd_,n_head_*head_dim_);
        B.wk=mat("attn_k.weight",n_embd_,n_kv_*head_dim_);
        B.wv=mat("attn_v.weight",n_embd_,n_kv_*head_dim_);
        B.wo=mat("attn_output.weight",n_head_*head_dim_,n_embd_);
        ++n_attn_;
    } else {
        const int channels=ssm_inner_+2*ssm_groups_*ssm_state_;
        B.in_proj=mat("ssm_in.weight",n_embd_,ssm_inner_+channels+ssm_heads_);
        B.conv=f32("ssm_conv1d.weight",ssm_width_,channels);
        B.conv_bias=f32("ssm_conv1d.bias",channels);
        B.dt_bias=f32("ssm_dt.bias",ssm_heads_);
        B.ssm_a=f32("ssm_a",1,ssm_heads_); B.ssm_d=f32("ssm_d",1,ssm_heads_);
        B.ssm_norm=f32("ssm_norm.weight",512,8);
        B.wo=mat("ssm_out.weight",ssm_inner_,n_embd_); ++n_conv_;
    }
}


size_t Nemotron::recurrent_floats() const {
    size_t channels=size_t(ssm_inner_)+2*size_t(ssm_groups_)*ssm_state_;
    return size_t(n_conv_)*(channels*(ssm_width_-1)+size_t(ssm_inner_)*ssm_state_);
}


int Nemotron::widest() const { return std::max(ssm_inner_, n_head_*head_dim_); }


// The attention layers' caches, and each convolution layer's two past inputs in state_.  Under --kv q8_0 a row is
// its codes and, in a second array, an fp16 scale a 32-value block (store_q8).
void Nemotron::alloc_caches() {
    size_t row=size_t(n_kv_)*head_dim_, channels=size_t(ssm_inner_)+2*size_t(ssm_groups_)*ssm_state_;
    float* st=state_;
    for(int il=0;il<(int)blocks_.size();il++) {
        Block& B=blocks_[size_t(il)]; if(!runs(il)) continue;
        if(B.attn) {
            B.keys=(uint16_t*)kv_alloc(row*sizeof(uint16_t),1); B.vals=(uint16_t*)kv_alloc(row*sizeof(uint16_t),1);
        } else if(!B.moe) {
            B.past=st; st+=channels*(ssm_width_-1); B.scan=st; st+=size_t(ssm_inner_)*ssm_state_;
        }
    }
    chunk_=(int)std::clamp<size_t>(kScoreFloats/(size_t(n_head_)*opt_.max_context),1,size_t(rows_));
}


// Per-token buffers hold rows_ tokens, row after row.
void Nemotron::assign_scratch() {
    const size_t n=size_t(rows_), heads=n*n_head_*head_dim_, kv=n*n_kv_*head_dim_;
    const size_t channels=size_t(ssm_inner_)+2*size_t(ssm_groups_)*ssm_state_;
    proj_=fbuf(n*(ssm_inner_+channels+ssm_heads_));
    ssm_xbc_=fbuf(channels); ssm_y_=fbuf(ssm_inner_); ssm_result_=fbuf(n*ssm_inner_);
    qraw_=fbuf(heads); kraw_=fbuf(kv); v_=fbuf(kv); att_=fbuf(heads);
    score_n_=std::max(size_t(chunk_)*n_head_*opt_.max_context,
        attend_split_floats(chunk_,n_head_,opt_.max_context,head_dim_));
    score_=fbuf(score_n_);
}


void Nemotron::save_layer(int il,int64_t,uint8_t* dst) {
    const Block& B=blocks_[size_t(il)]; if(!B.past) return;
    size_t channels=size_t(ssm_inner_)+2*size_t(ssm_groups_)*ssm_state_;
    size_t count=channels*(ssm_width_-1)+size_t(ssm_inner_)*ssm_state_;
    ck(cudaMemcpyAsync(dst+size_t(B.past-state_)*sizeof(float),B.past,count*sizeof(float),
       cudaMemcpyDeviceToHost,cs(st_)),"save Nemotron state");
}


// The attention layers' rows of the whole context.  Under --kv q8_0 a row is its codes and, in a second array, a
// scale every 32 of them; the two are saved one after the other on each side, as Flint's full layers' are.
size_t Nemotron::card_row_bytes() const {
    const size_t code_row = (size_t) n_kv_ * head_dim_ * (q8() ? 1 : sizeof(uint16_t));
    const size_t scale_row = q8() ? (size_t) n_kv_ * (head_dim_ / 32) * sizeof(uint16_t) : 0;
    return (size_t) n_attn_ * 2 * (code_row + scale_row);
}

void Nemotron::save_card_rows(int64_t first, int64_t n, uint8_t* dst) {
    restrata::nemotron::validate_saved_rows(first,n,opt_.max_context);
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

void Nemotron::load_card_rows(const uint8_t* src, int64_t from, int64_t count, int64_t first, int64_t n) {
    restrata::nemotron::validate_restored_rows(from,count,first,n,opt_.max_context);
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

// Mamba2 projection, convolution/scan and grouped gated RMS norm.
void Nemotron::conv(Block& B,int n) {
    const size_t channels=size_t(ssm_inner_)+2*size_t(ssm_groups_)*ssm_state_;
    const size_t projected=size_t(ssm_inner_)+channels+ssm_heads_;
    lin(B.in_proj,xn_,proj_,n,xq_);
    for(int i=0;i<n;i++) {
        const float* z=proj_+size_t(i)*projected;
        int rc=granite_mamba_step(ssm_heads_,ssm_inner_/ssm_heads_,ssm_groups_,ssm_state_,ssm_width_,
            z+ssm_inner_,z,z+ssm_inner_+channels,fp(B.conv),B.conv_bias.p ? fp(B.conv_bias) : nullptr,
            fp(B.dt_bias),fp(B.ssm_a),fp(B.ssm_d),fp(B.ssm_norm),rms_eps_,B.past,B.scan,
            ssm_xbc_,ssm_y_,ssm_result_+size_t(i)*ssm_inner_,st_);
        if(rc) throw std::runtime_error("Nemotron: Mamba kernel launch failed: "+std::to_string(rc));
    }
    lin(B.wo,ssm_result_,ao_,n);
}


// Causal GQA as in the inspected Nemotron-H graph: no Q/K norm or explicit RoPE.
void Nemotron::attn(Block& B,int64_t pos,int n) {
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
void Nemotron::attn_rows(Block&,int) { throw std::logic_error("Nemotron: batched sequences not supported"); }


// The recordings of an attention layer's head are numbered by the rows they are sized for.
int Nemotron::head_key(int,int) const { return 0; }


void Nemotron::dense_ffn(Block&,int,int) { throw std::logic_error("Nemotron: dense FFN not supported"); }


// Each block uses one pre-RMS norm, one branch, and one residual addition.
void Nemotron::layer_head(Layer& L,int il,int n) {
    // The deliberately simple first pass cannot handle batched prompts or
    // graph capture; these options must be rejected before this becomes live.
    token_failure_.run([&] {
    if(n!=1) throw std::logic_error("Nemotron draft: only one token per call");
    Block& B=blocks_[size_t(il)];
    kernels::native_add_rms_norm_q8_1(r_,nullptr,fp(L.attn_norm),xn_,xq_,n_embd_,n,rms_eps_,sum_threads(n_embd_),st_);
    if(B.moe) {
        // Experimental opt-in path. The runner reads xn_ on this stream,
        // routes on CPU, validates the weight slices, then stages the experts.
        if(!moe_runner_) throw std::logic_error("Nemotron MoE runner not initialized");
        const int error=nemotron_gpu_run(moe_runner_,il,xn_,ao_,st_);
        if(error) throw std::runtime_error("Nemotron MoE layer="+std::to_string(il)+" pos="+std::to_string(pos_)+
            " phase="+nemotron_gpu_error(moe_runner_)+" HIP="+std::to_string(error)+"; unload the model before retrying");
    } else if(B.attn) attn(B,pos_,n); else conv(B,n);
    axpy(ao_,1.f,r_,n*n_embd_,true,st_);
    // This first, deliberately synchronous path must observe asynchronous
    // kernel failures while the failure latch still owns the layer call. An
    // earlier layer may already have mutated state: any error requires unload.
    // This does not cover failures outside layer_head or prove GPU recovery.
    ck(cudaStreamSynchronize(cs(st_)), "Nemotron layer completion");
    }); // Earlier layers may have changed state. A failure requires unload.
}


void Nemotron::layer_tail(Layer&,int,int) {
    throw std::logic_error("Nemotron draft: generic MoE tail must not run");
}


void Nemotron::output_rows(int first, int rows, float* h) {
    rms_norm(r_ + (size_t) first * n_embd_, fp(out_norm_), h, n_embd_, rows, rms_eps_, st_);
}

void Nemotron::route(int,const float*,int32_t,int*,float*,float*) const {
    throw std::logic_error("Nemotron draft: generic router must not run");
}
bool Nemotron::route_card(int,int,int32_t*,float*) { return false; }
void Nemotron::moe_shared(const Layer&,int,int) {
    throw std::logic_error("Nemotron draft: generic shared expert must not run");
}
void Nemotron::finish_logits(float*,int) {}

}  // namespace strata::poly
