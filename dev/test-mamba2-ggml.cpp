// Optional parity test against the CPU ggml bundled with pinned PolyStrata.
#include "../engine-reference/mamba2.hpp"
#include "ggml.h"
#include "ggml-cpu.h"
#include <cassert>
#include <cmath>
#include <cstring>
#include <iostream>
using namespace restrata::reference;
static void close(float a, float b) { if (std::abs(a-b)>2e-5f*(1+std::abs(b))) { std::cerr << a << " != " << b << '\n'; std::abort(); } }
int main() {
#ifdef RESTRATA_NEMOTRON_TEST_SHAPE
    const Mamba2Shape s{64,64,8,128,4};
#else
    const Mamba2Shape s{4,2,2,3,4};
#endif
    const int T=5, I=s.inner(), CH=s.channels(), H=s.heads, G=s.groups, N=s.state, W=s.conv_width;
    Mamba2Weights w;
    for(int c=0;c<CH;c++) for(int k=0;k<W;k++) w.conv.push_back((float)((c*3+k)%9-4)/10);
    for(int c=0;c<CH;c++) w.conv_bias.push_back((c%5-2)*0.01f);
    for(int h=0;h<H;h++) { w.a.push_back(-0.1f*(h+1)); w.d.push_back(0.2f*(h+1)); w.dt_bias.push_back(0.01f*h); }
    Mamba2Reference oracle(s,w);
    const int EMB=6, PROJ=I+CH+H;
    std::vector<float> in_weight(EMB*PROJ), out_weight(I*EMB), norm_weight(I);
    for (size_t i=0;i<in_weight.size();i++) in_weight[i]=float(int(i%13)-6)*0.025f;
    for (size_t i=0;i<out_weight.size();i++) out_weight[i]=float(int(i%9)-4)*0.04f;
    for (int i=0;i<I;i++) norm_weight[i]=0.8f+i*0.03f;
    Mamba2MixerReference mixer(s,EMB,1e-5f,w,in_weight,out_weight,norm_weight);
    ggml_context* ctx=ggml_init({64*1024*1024,nullptr,false}); assert(ctx);
    auto* inp=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,EMB,T);
    auto* in_w=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,EMB,PROJ);
    std::vector<std::vector<float>> embeds(T,std::vector<float>(EMB)), zs(T,std::vector<float>(I));
    std::memcpy(in_w->data,in_weight.data(),ggml_nbytes(in_w));
    for (int t=0;t<T;t++) for(int i=0;i<EMB;i++)
        ((float*)inp->data)[t*EMB+i]=embeds[t][i]=float((t*7+i*3)%17-8)*0.12f;
    auto* projected=ggml_mul_mat(ctx,in_w,inp);
    auto* proj_graph=ggml_new_graph(ctx); ggml_build_forward_expand(proj_graph,projected);
    assert(ggml_graph_compute_with_ctx(ctx,proj_graph,1)==GGML_STATUS_SUCCESS);
    auto* sx=ggml_new_tensor_3d(ctx,GGML_TYPE_F32,W-1+T,CH,1);
    auto* cw=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,W,CH);
    std::memset(sx->data,0,ggml_nbytes(sx)); std::memcpy(cw->data,w.conv.data(),ggml_nbytes(cw));
    std::vector<std::vector<float>> tokens(T,std::vector<float>(CH)), dts(T,std::vector<float>(H));
    for(int t=0;t<T;t++) for(int c=0;c<CH;c++) {
        tokens[t][c]=((float*)projected->data)[t*PROJ+I+c];
        ((float*)sx->data)[c*(W-1+T)+(W-1)+t]=tokens[t][c];
    }
    auto* conv=ggml_ssm_conv(ctx,sx,cw); auto* graph=ggml_new_graph(ctx); ggml_build_forward_expand(graph,conv);
    assert(ggml_graph_compute_with_ctx(ctx,graph,1)==GGML_STATUS_SUCCESS);
    auto* state=ggml_new_tensor_4d(ctx,GGML_TYPE_F32,N,s.head_dim,H,1);
    auto* x=ggml_new_tensor_4d(ctx,GGML_TYPE_F32,s.head_dim,H,T,1);
    auto* dt=ggml_new_tensor_3d(ctx,GGML_TYPE_F32,H,T,1);
    auto* a=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,1,H);
    auto* b=ggml_new_tensor_4d(ctx,GGML_TYPE_F32,N,G,T,1);
    auto* c=ggml_new_tensor_4d(ctx,GGML_TYPE_F32,N,G,T,1);
    auto* ids=ggml_new_tensor_1d(ctx,GGML_TYPE_I32,1);
    std::memset(state->data,0,ggml_nbytes(state)); std::memcpy(a->data,w.a.data(),ggml_nbytes(a)); ((int*)ids->data)[0]=0;
    for(int t=0;t<T;t++) {
        for(int h=0;h<H;h++) { dts[t][h]=((float*)projected->data)[t*PROJ+I+CH+h]; ((float*)dt->data)[t*H+h]=dts[t][h]+w.dt_bias[h]; }
        for(int j=0;j<I;j++) zs[t][j]=((float*)projected->data)[t*PROJ+j];
        for(int j=0;j<CH;j++) {
            float v=silu(((float*)conv->data)[t*CH+j]+w.conv_bias[j]);
            if(j<I) ((float*)x->data)[t*I+j]=v;
            else if(j<I+G*N) ((float*)b->data)[t*G*N+j-I]=v;
            else ((float*)c->data)[t*G*N+j-I-G*N]=v;
        }
    }
    auto* result=ggml_ssm_scan(ctx,state,x,dt,a,b,c,ids,1); auto* scan_graph=ggml_new_graph(ctx); ggml_build_forward_expand(scan_graph,result);
    assert(ggml_graph_compute_with_ctx(ctx,scan_graph,1)==GGML_STATUS_SUCCESS);
    for(int t=0;t<T;t++) {
        auto output=oracle.step(tokens[t],dts[t]);
        for(int j=0;j<I;j++) close(output[j],((float*)result->data)[t*I+j]+w.d[j/s.head_dim]*((float*)x->data)[t*I+j]);
    }
    for(size_t j=0;j<oracle.scan_state().size();j++) close(oracle.scan_state()[j],((float*)result->data)[T*I+j]);
    // Compare the entire F32 projected Mamba-2 mixer for all tokens and final state.
    auto* out_w=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,I,EMB);
    auto* scale_m=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,I/G,G);
    std::memcpy(out_w->data,out_weight.data(),ggml_nbytes(out_w));
    std::memcpy(scale_m->data,norm_weight.data(),ggml_nbytes(scale_m));
    for(int t=0;t<T;t++) {
        auto* gy=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,I/G,G);
        auto* gz=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,I/G,G);
        for(int j=0;j<I;j++) {
            ((float*)gy->data)[j]=((float*)result->data)[t*I+j]+w.d[j/s.head_dim]*((float*)x->data)[t*I+j];
            ((float*)gz->data)[j]=zs[t][j];
        }
        auto* norm_out=ggml_mul(ctx,ggml_rms_norm(ctx,ggml_swiglu_split(ctx,gz,gy),1e-5f),scale_m);
        auto* vector=ggml_reshape_2d(ctx,norm_out,I,1);
        auto* expected=ggml_mul_mat(ctx,out_w,vector);
        auto* output_graph=ggml_new_graph(ctx); ggml_build_forward_expand(output_graph,expected);
        assert(ggml_graph_compute_with_ctx(ctx,output_graph,1)==GGML_STATUS_SUCCESS);
        auto actual=mixer.step(embeds[t]);
        for(int j=0;j<EMB;j++) close(actual[j],((float*)expected->data)[j]);
    }
    for(size_t j=0;j<mixer.scan().scan_state().size();j++) close(mixer.scan().scan_state()[j],((float*)result->data)[T*I+j]);
    auto split=mixer; auto last=split.step(embeds[0]);
    mixer.reset(); mixer.step(embeds[0]);
    assert(last!=mixer.step(embeds[0])); // reset must drop prior recurrent context

    // Test gating and per-group RMS norm against ggml as separate operations.
    auto* ygate=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,I/G,G);
    auto* z=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,I/G,G);
    auto* scale=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,I/G,G);
    std::vector<float> yv(I), zv(I), sv(I);
    for(int i=0;i<I;i++) {
        yv[i]=0.13f*(i-3); zv[i]=0.21f*(i-2); sv[i]=0.5f+0.11f*i;
        ((float*)ygate->data)[i]=yv[i]; ((float*)z->data)[i]=zv[i]; ((float*)scale->data)[i]=sv[i];
    }
    auto* gated=ggml_swiglu_split(ctx,z,ygate);
    auto* norm=ggml_mul(ctx,ggml_rms_norm(ctx,gated,1e-5f),scale);
    auto* norm_graph=ggml_new_graph(ctx); ggml_build_forward_expand(norm_graph,norm);
    assert(ggml_graph_compute_with_ctx(ctx,norm_graph,1)==GGML_STATUS_SUCCESS);
    auto our_norm=gated_rms(yv,zv,sv,G,1e-5f);
    for(int i=0;i<I;i++) close(our_norm[i],((float*)norm->data)[i]);
    ggml_free(ctx); std::cout << "Mamba2 projected mixer and recurrent state match pinned ggml CPU\n";
}
