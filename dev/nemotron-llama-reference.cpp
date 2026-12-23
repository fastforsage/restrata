// Diagnostic CPU oracle for forced tokens and selected raw logits.
// Builds against PolyStrata's pinned llama.cpp (3cf03257...). No sampling.
#include "llama.h"
#include "ggml-backend.h"
#include <cerrno>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include <string>

static bool parse(const char* p,size_t limit,std::vector<int>& out) {
    if(!p || !*p) return false;
    while(*p) {
        if(*p<'0' || *p>'9') return false;
        errno=0; char* end=nullptr; long n=std::strtol(p,&end,10);
        if(errno || end==p || n<0 || n>=131072 || (*end && *end!=',')) return false;
        out.push_back(static_cast<int>(n)); if(out.size()>limit) return false;
        if(!*end) return true;
        p=end+1;
    }
    return false;
}
struct TraceState { int pass=0; size_t pos=0; };
static bool trace_block(ggml_tensor* t,bool ask,void* data) {
    const char* name=ggml_get_name(t);
    constexpr const char* prefix="nemotron_h_block_out-";
    if(std::strncmp(name,prefix,std::strlen(prefix))!=0) return false;
    if(ask) return true;
    if(t->type!=GGML_TYPE_F32 || ggml_nelements(t)<2) return false;
    float v[2]; ggml_backend_tensor_get(t,v,0,sizeof(v));
    const auto* state=static_cast<const TraceState*>(data);
    std::fprintf(stderr,"TRACE %d %zu %s %.9g %.9g\n",state->pass,state->pos,name+std::strlen(prefix),double(v[0]),double(v[1]));
    return true;
}
int main(int argc,char** argv) {
    if(argc!=4 && argc!=5) { std::fprintf(stderr,"usage: %s MODEL.gguf TOKENS_CSV LOGIT_ROWS_CSV|all [--batch]\n",argv[0]); return 2; }
    const bool batch_mode=argc==5;
    if(batch_mode && std::strcmp(argv[4],"--batch")!=0) { std::fprintf(stderr,"invalid option\n"); return 2; }
    if(batch_mode && std::getenv("NEMOTRON_TRACE")) { std::fprintf(stderr,"trace supports sequential decoding only\n"); return 2; }
    std::vector<int> tokens,rows;
    const bool all=std::string(argv[3])=="all";
    if(all) { rows.reserve(131072); for(int i=0;i<131072;++i) rows.push_back(i); }
    if(!parse(argv[2],8,tokens) || (!all && !parse(argv[3],32,rows))) {
        std::fprintf(stderr,"invalid tokens or rows (1..8 tokens, 1..32 rows, IDs 0..131071)\n"); return 2;
    }
    llama_backend_init();
    auto mp=llama_model_default_params(); mp.n_gpu_layers=0;
    mp.use_extra_bufts=false; // avoid duplicating the huge model into CPU repack buffers
    auto* model=llama_model_load_from_file(argv[1],mp);
    if(!model) { std::fprintf(stderr,"model load failed\n"); llama_backend_free(); return 1; }
    const int vocab=llama_vocab_n_tokens(llama_model_get_vocab(model));
    char architecture[64] = {};
    const int got=llama_model_meta_val_str(model,"general.architecture",architecture,sizeof(architecture));
    if(got<0 || std::strcmp(architecture,"nemotron_h_moe")!=0 || vocab!=131072 ||
       llama_model_n_layer(model)!=52 || llama_model_n_embd(model)!=2688) {
        std::fprintf(stderr,"unexpected architecture or model geometry\n");
        llama_model_free(model); llama_backend_free(); return 1;
    }
    TraceState trace;
    auto cp=llama_context_default_params();
    if(std::getenv("NEMOTRON_TRACE")) { cp.cb_eval=trace_block; cp.cb_eval_user_data=&trace; }
    cp.n_ctx=128; cp.n_batch=batch_mode?8:1; cp.n_ubatch=batch_mode?8:1; cp.n_seq_max=1;
    cp.n_threads=8; cp.n_threads_batch=8;
    auto* ctx=llama_init_from_model(model,cp);
    if(!ctx) { std::fprintf(stderr,"context creation failed\n"); llama_model_free(model); llama_backend_free(); return 1; }
    int rc=0;
    for(int pass=0;pass<2 && !rc;pass++) {
        if(pass) llama_memory_clear(llama_get_memory(ctx),true);
        if(batch_mode) {
            llama_batch batch=llama_batch_init(static_cast<int32_t>(tokens.size()),0,1);
            batch.n_tokens=static_cast<int32_t>(tokens.size());
            for(size_t pos=0;pos<tokens.size();++pos) {
                batch.token[pos]=tokens[pos]; batch.pos[pos]=static_cast<llama_pos>(pos);
                batch.n_seq_id[pos]=1; batch.seq_id[pos][0]=0; batch.logits[pos]=1;
            }
            const int result=llama_decode(ctx,batch);
            llama_batch_free(batch);
            if(result!=0) { std::fprintf(stderr,"batch decode failed\n"); rc=1; break; }
            for(size_t pos=0;pos<tokens.size() && !rc;++pos) {
                const float* logits=llama_get_logits_ith(ctx,static_cast<int32_t>(pos));
                if(!logits) { std::fprintf(stderr,"batch logits unavailable\n"); rc=1; break; }
                for(int row:rows) {
                    if(!std::isfinite(logits[row])) { std::fprintf(stderr,"nonfinite batch logit\n"); rc=1; break; }
                    std::printf("LOGIT %d %zu %d %d %.9g\n",pass,pos,tokens[pos],row,double(logits[row]));
                }
            }
            continue;
        }
        for(size_t pos=0;pos<tokens.size();pos++) {
            trace.pass=pass; trace.pos=pos;
            llama_token token=tokens[pos];
            if(llama_decode(ctx,llama_batch_get_one(&token,1))!=0) { std::fprintf(stderr,"decode failed\n"); rc=1; break; }
            const float* logits=llama_get_logits_ith(ctx,-1);
            if(!logits) { std::fprintf(stderr,"logits unavailable\n"); rc=1; break; }
            for(int row:rows) {
                if(!std::isfinite(logits[row])) { std::fprintf(stderr,"nonfinite logit\n"); rc=1; break; }
                std::printf("LOGIT %d %zu %d %d %.9g\n",pass,pos,int(token),row,double(logits[row]));
            }
            if(rc) break;
        }
    }
    llama_free(ctx); llama_model_free(model); llama_backend_free(); return rc;
}
