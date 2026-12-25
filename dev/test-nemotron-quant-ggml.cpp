// Synthetic quantized matrix-vector parity with pinned ggml CPU, not the real weights.
#include "../poly-nemotron/quant_moe.hpp"
#include "nemotron-output-q8.hpp"
#include "ggml.h"
#include "ggml-cpu.h"
#include <cassert>
#include <cmath>
#include <cstring>
#include <iostream>
#include <vector>
int main() {
    constexpr int cols=256, rows=13;
    std::vector<float> data(cols*rows), x(cols), decoded(cols);
    for(int i=0;i<cols*rows;i++) data[i]=std::sin(float(i)*0.127f)*float(i%11+1)/7.f;
    for(int i=0;i<cols;i++) x[i]=std::cos(float(i)*0.213f)*float(i%7+1)/5.f;
    std::vector<std::uint8_t> qx(ggml_row_size(GGML_TYPE_Q8_0, cols));
    std::vector<float> xq(cols);
    assert(ggml_quantize_chunk(GGML_TYPE_Q8_0,x.data(),qx.data(),0,1,cols,nullptr)==qx.size());
    ggml_get_type_traits(GGML_TYPE_Q8_0)->to_float(qx.data(),xq.data(),cols);
    auto emulated=x; nemotron_output_q8(emulated);
    for(int i=0;i<cols;++i) assert(emulated[i]==xq[i]);
    std::vector<float> zeros(64,0.f); nemotron_output_q8(zeros);
    for(float v:zeros) assert(v==0.f);
    bool rejected=false;
    try { std::vector<float> bad(33); nemotron_output_q8(bad); }
    catch(const std::invalid_argument&) { rejected=true; }
    assert(rejected);
    for(auto type : {GGML_TYPE_Q4_0, GGML_TYPE_Q8_0}) {
        const auto stride=ggml_row_size(type,cols);
        std::vector<std::uint8_t> q(stride*rows);
        assert(ggml_quantize_chunk(type,data.data(),q.data(),0,rows,cols,nullptr)==q.size());
        auto ours=restrata::nemotron::matvec(q,x,rows,type==GGML_TYPE_Q4_0);
        auto ours_quant_x=restrata::nemotron::matvec(q,xq,rows,type==GGML_TYPE_Q4_0);
        auto* ctx=ggml_init({16*1024*1024,nullptr,false}); assert(ctx);
        auto* w=ggml_new_tensor_2d(ctx,type,cols,rows);
        auto* in=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,cols,1);
        std::memcpy(w->data,q.data(),q.size()); std::memcpy(in->data,x.data(),cols*sizeof(float));
        auto* out=ggml_mul_mat(ctx,w,in);
        auto* graph=ggml_new_graph(ctx); ggml_build_forward_expand(graph,out);
        assert(ggml_graph_compute_with_ctx(ctx,graph,1)==GGML_STATUS_SUCCESS);
        for(int r=0;r<rows;r++) {
            ggml_get_type_traits(type)->to_float(q.data()+r*stride,decoded.data(),cols);
            float reference=0; for(int i=0;i<cols;i++) reference+=decoded[i]*x[i];
            assert(std::abs(ours[r]-reference)<1e-5f*(1+std::abs(reference)));
            // ggml CPU quantizes the activation to Q8_0 before the dot product.
            assert(std::abs(ours_quant_x[r]-static_cast<float*>(out->data)[r])<1e-4f*(1+std::abs(ours_quant_x[r])));
        }
        ggml_free(ctx);
    }
    // Live tie policy vs pinned ggml CPU argsort_top_k, with exact equal
    // selection scores and distinct expert identities. Different ggml backends
    // or C++ standard libraries may use a different equal-key order.
    {
        constexpr int E=128, K=6;
        std::vector<float> logits(E,0.f), bias(E,0.f);
        auto chosen=restrata::nemotron::route(logits,bias,K,2.5f,true);
        auto* ctx=ggml_init({4*1024*1024,nullptr,false}); assert(ctx);
        auto* scores=ggml_new_tensor_1d(ctx,GGML_TYPE_F32,E);
        for(int i=0;i<E;++i) static_cast<float*>(scores->data)[i]=0.5f;
        auto* ids=ggml_argsort_top_k(ctx,scores,K);
        auto* graph=ggml_new_graph(ctx); ggml_build_forward_expand(graph,ids);
        assert(ggml_graph_compute_with_ctx(ctx,graph,1)==GGML_STATUS_SUCCESS);
        for(int i=0;i<K;++i) assert(chosen[i].index==size_t(static_cast<int32_t*>(ids->data)[i]));
        ggml_free(ctx);
    }
    // Full toy MoE: distinct routed experts and a shared branch. Compare our
    // mixed-quant block with independent ggml F32 operations on dequantized
    // weights (ggml quantized matmul instead quantizes activations internally).
    {
        constexpr int N=32, NH=64, E=3;
        using restrata::nemotron::Expert;
        auto make_weight=[](ggml_type type, int nr, int nc, int seed) {
            std::vector<float> f(nr*nc);
            for(int j=0;j<nr*nc;j++) f[j]=std::sin(float(j+seed)*0.13f)*0.13f;
            std::vector<std::uint8_t> q(ggml_row_size(type,nc)*nr);
            assert(ggml_quantize_chunk(type,f.data(),q.data(),0,nr,nc,nullptr)==q.size());
            return q;
        };
        std::vector<Expert> es;
        for(int i=0;i<E;i++) es.push_back({make_weight(GGML_TYPE_Q4_0,NH,N,10+i),
                                           make_weight(GGML_TYPE_Q4_0,N,NH,20+i)});
        Expert shared{make_weight(GGML_TYPE_Q8_0,NH,N,30),make_weight(GGML_TYPE_Q8_0,N,NH,40)};
        std::vector<float> input(N),router(N*E),bias{0.25f,0.f,-0.1f};
        for(int i=0;i<N;i++) input[i]=std::cos(i*0.17f);
        for(int i=0;i<N*E;i++) router[i]=std::sin(i*0.07f)*0.1f;
        auto result=restrata::nemotron::moe(input,router,bias,es,shared,NH,NH,2);
        auto* ctx=ggml_init({16*1024*1024,nullptr,false}); assert(ctx);
        auto* xg=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,N,1);
        auto* rw=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,N,E);
        std::memcpy(xg->data,input.data(),N*sizeof(float)); std::memcpy(rw->data,router.data(),router.size()*sizeof(float));
        auto* logits=ggml_mul_mat(ctx,rw,xg);
        auto* lg=ggml_new_graph(ctx); ggml_build_forward_expand(lg,logits);
        assert(ggml_graph_compute_with_ctx(ctx,lg,1)==GGML_STATUS_SUCCESS);
        auto* lv=static_cast<float*>(logits->data);
        std::vector<float> probs(E); std::vector<int> order{0,1,2};
        for(int i=0;i<E;i++) probs[i]=1.f/(1.f+std::exp(-lv[i]));
        std::sort(order.begin(),order.end(),[&](int a,int b){return probs[a]+bias[a]>probs[b]+bias[b];});
        auto branch=[&](const Expert& e,ggml_type type) {
            auto* up=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,N,NH);
            auto* down=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,NH,N);
            auto* uf=static_cast<float*>(up->data); auto* df=static_cast<float*>(down->data);
            const auto* traits=ggml_get_type_traits(type);
            for(int r=0;r<NH;r++) traits->to_float(e.up.data()+r*ggml_row_size(type,N),uf+r*N,N);
            for(int r=0;r<N;r++) traits->to_float(e.down.data()+r*ggml_row_size(type,NH),df+r*NH,NH);
            auto* act=ggml_relu(ctx,ggml_mul_mat(ctx,up,xg));
            auto* y=ggml_mul_mat(ctx,down,ggml_sqr(ctx,act));
            auto* g=ggml_new_graph(ctx); ggml_build_forward_expand(g,y);
            assert(ggml_graph_compute_with_ctx(ctx,g,1)==GGML_STATUS_SUCCESS);
            return y;
        };
        auto* sy=branch(shared,GGML_TYPE_Q8_0);
        auto* y0=branch(es[order[0]],GGML_TYPE_Q4_0);
        auto* y1=branch(es[order[1]],GGML_TYPE_Q4_0);
        float denom=std::max(probs[order[0]]+probs[order[1]],6.103515625e-5f);
        float w0=2.5f*probs[order[0]]/denom, w1=2.5f*probs[order[1]]/denom;
        for(int i=0;i<N;i++) {
            float expected=static_cast<float*>(sy->data)[i]+w0*static_cast<float*>(y0->data)[i]+w1*static_cast<float*>(y1->data)[i];
            assert(std::abs(result[i]-expected)<1e-5f*(1+std::abs(expected)));
        }
        ggml_free(ctx);
        std::cout << "Nemotron synthetic mixed-quant MoE block vs ggml CPU: OK\n";
    }
    std::cout << "Nemotron Q4_0/Q8_0 synthetic matvec vs pinned ggml CPU: OK\n";
}
