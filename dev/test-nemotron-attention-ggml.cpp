// Synthetic GQA with 32 Q / 2 KV heads and 128-dimensional heads, compared
// to explicit ggml CPU matmul + softmax, not to a real model graph.
#include "../poly-nemotron/attention.hpp"
#include "ggml.h"
#include "ggml-cpu.h"
#include <cassert>
#include <cmath>
#include <cstring>
#include <iostream>
#include <vector>
int main() {
    constexpr int H=32,K=2,D=128,T=3;
    restrata::nemotron::Attention reference(H,K,D,T);
    std::vector<std::vector<float>> keys,vals;
    for(int t=0;t<T;t++) {
        std::vector<float> q(H*D),k(K*D),v(K*D);
        for(int i=0;i<H*D;i++) q[i]=std::sin(float(t*41+i)*0.11f);
        for(int i=0;i<K*D;i++) { k[i]=std::cos(float(t*31+i)*0.07f); v[i]=std::sin(float(t*17+i)*0.19f); }
        keys.push_back(k); vals.push_back(v);
        auto actual=reference.step(q,k,v);
        for(int h=0;h<H;h++) {
            auto* ctx=ggml_init({2*1024*1024,nullptr,false}); assert(ctx);
            auto* kw=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,D,t+1);
            auto* qq=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,D,1);
            auto* vw=ggml_new_tensor_2d(ctx,GGML_TYPE_F32,t+1,D);
            int kv=h/(H/K);
            for(int j=0;j<=t;j++) for(int d=0;d<D;d++) {
                static_cast<float*>(kw->data)[j*D+d]=keys[j][kv*D+d];
                static_cast<float*>(vw->data)[d*(t+1)+j]=vals[j][kv*D+d];
            }
            std::memcpy(qq->data,q.data()+h*D,D*sizeof(float));
            auto* scores=ggml_scale(ctx,ggml_mul_mat(ctx,kw,qq),1.f/std::sqrt(float(D)));
            auto* out=ggml_mul_mat(ctx,vw,ggml_soft_max(ctx,scores));
            auto* graph=ggml_new_graph(ctx); ggml_build_forward_expand(graph,out);
            assert(ggml_graph_compute_with_ctx(ctx,graph,1)==GGML_STATUS_SUCCESS);
            for(int d=0;d<D;d++) {
                float expected=static_cast<float*>(out->data)[d];
                assert(std::abs(expected-actual[h*D+d]) < 1e-5f*(1+std::abs(expected)));
            }
            ggml_free(ctx);
        }
    }
    std::cout << "Nemotron synthetic causal GQA vs pinned ggml CPU: OK\n";
}
