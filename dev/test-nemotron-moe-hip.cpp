// Opt-in synthetic GPU test; no model or service. Compiled in the image only.
#include "../engine-reference/nemotron_moe_runner_hip.hpp"
#include "../poly-nemotron/quant_moe.hpp"
#include "gpu-test-log.hpp"
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <algorithm>
#include <memory>
#include <vector>
namespace nh=restrata::nemotron_hip;
static void check(hipError_t e) { if(e!=hipSuccess) { std::cerr<<hipGetErrorString(e)<<'\n'; std::exit(1); } }
struct Device {
    void* p=nullptr;
    explicit Device(size_t n) { check(hipMalloc(&p,n)); }
    ~Device() { if(p) hipFree(p); }
    Device(const Device&)=delete;
    Device& operator=(const Device&)=delete;
};
static void run(int rows,int cols,bool q4) {
    const size_t block=q4?18:34, stride=size_t(cols/32)*block;
    std::vector<std::uint8_t> weights(rows*stride);
    std::vector<float> input(cols),out(rows);
    for(int i=0;i<cols;++i) input[i]=std::sin(float(i)*0.037f)*0.2f;
    for(int row=0;row<rows;++row) for(int k=0;k<cols/32;++k) {
        auto* b=weights.data()+size_t(row)*stride+size_t(k)*block;
        b[0]=0; b[1]=0x28; // fp16 0.03125
        for(size_t j=2;j<block;++j) b[j]=std::uint8_t((row*7+k*13+j*3)&255);
    }
    Device dw(weights.size()), dx(input.size()*sizeof(float)), dy(out.size()*sizeof(float));
    check(hipMemcpy(dw.p,weights.data(),weights.size(),hipMemcpyHostToDevice));
    check(hipMemcpy(dx.p,input.data(),input.size()*sizeof(float),hipMemcpyHostToDevice));
    for(bool relu2 : {false,true}) {
        const auto start=std::chrono::steady_clock::now();
        std::cout << "[RUN] matvec type=" << (q4?"Q4_0":"Q8_0") << " rows=" << rows
                  << " cols=" << cols << " relu_squared=" << relu2 << std::endl;
        float max_abs=0.f;
        check(nh::matvec(static_cast<std::uint8_t*>(dw.p),static_cast<float*>(dx.p),
                         static_cast<float*>(dy.p),rows,cols,q4,relu2,nullptr));
        check(hipDeviceSynchronize());
        check(hipMemcpy(out.data(),dy.p,out.size()*sizeof(float),hipMemcpyDeviceToHost));
        for(int row=0;row<rows;++row) {
            auto* p=weights.data()+size_t(row)*stride;
            float want=q4?restrata::nemotron::q4_dot(p,input.data(),cols)
                         :restrata::nemotron::q8_dot(p,input.data(),cols);
            if(relu2) { want=std::max(want,0.f); want*=want; }
            if(std::isfinite(out[row]) && std::isfinite(want)) max_abs=std::max(max_abs,std::abs(out[row]-want));
            if(!std::isfinite(out[row]) || !std::isfinite(want) || std::abs(out[row]-want)>2e-4f*(1.f+std::abs(want))) {
                std::cerr<<"row "<<row<<" GPU="<<out[row]<<" CPU="<<want<<'\n'; std::exit(1);
            }
        }
        const auto ms=std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now()-start).count();
        std::cout << "[PASS] matvec max_abs=" << max_abs << " checked_rows=" << rows << " elapsed_ms=" << ms << std::endl;
    }
}
// A malformed synthetic scale must not be silently converted to zero by
// ReLU². This is a device behavior test, not GGUF validation or model parity.
static void nan_scale() {
    std::vector<std::uint8_t> q(18,0x88); q[0]=0; q[1]=0x7e; // fp16 NaN
    std::vector<float> x(32,1.f),out(1,0.f);
    Device dw(q.size()),dx(x.size()*sizeof(float)),dy(sizeof(float));
    check(hipMemcpy(dw.p,q.data(),q.size(),hipMemcpyHostToDevice));
    check(hipMemcpy(dx.p,x.data(),x.size()*sizeof(float),hipMemcpyHostToDevice));
    for(bool relu : {false,true}) {
        check(nh::matvec(static_cast<std::uint8_t*>(dw.p),static_cast<float*>(dx.p),
                         static_cast<float*>(dy.p),1,32,true,relu,nullptr));
        check(hipDeviceSynchronize());
        check(hipMemcpy(out.data(),dy.p,sizeof(float),hipMemcpyDeviceToHost));
        if(!std::isnan(out[0])) { std::cerr<<"NaN scale was not propagated\n"; std::exit(1); }
    }
}
// Small, complete shared + two routed branches with independent scalar dots.
// Selection is supplied by the host; this does not test router math or caches.
static void moe_toy() {
    constexpr int E=32,H=64,S=64,N=2;
    auto make=[](int rows,int cols,bool q4,int seed) {
        const size_t block=q4?18:34, stride=size_t(cols/32)*block;
        std::vector<std::uint8_t> data(rows*stride);
        for(int row=0;row<rows;++row) for(int b=0;b<cols/32;++b) {
            auto* p=data.data()+size_t(row)*stride+size_t(b)*block;
            p[0]=0; p[1]=0x24; // fp16 0.015625
            for(size_t j=2;j<block;++j) p[j]=std::uint8_t((seed+row*7+b*11+j*3)&255);
        }
        return data;
    };
    auto su=make(S,E,false,2),sd=make(E,S,false,3);
    std::vector<std::vector<std::uint8_t>> ups,downs;
    for(int i=0;i<N;++i) { ups.push_back(make(H,E,true,7+i)); downs.push_back(make(E,H,true,15+i)); }
    std::vector<float> x(E); for(int i=0;i<E;++i) x[i]=std::cos(float(i)*0.2f);
    auto branch=[&](const auto& up,const auto& down,int width,bool q4) {
        std::vector<float> mid(width),y(E);
        size_t up_stride=size_t(E/32)*(q4?18:34), down_stride=size_t(width/32)*(q4?18:34);
        for(int i=0;i<width;++i) {
            auto* p=up.data()+size_t(i)*up_stride;
            float v=q4?restrata::nemotron::q4_dot(p,x.data(),E):restrata::nemotron::q8_dot(p,x.data(),E);
            v=std::max(0.f,v); mid[i]=v*v;
        }
        for(int i=0;i<E;++i) {
            auto* p=down.data()+size_t(i)*down_stride;
            y[i]=q4?restrata::nemotron::q4_dot(p,mid.data(),width):restrata::nemotron::q8_dot(p,mid.data(),width);
        }
        return y;
    };
    auto want=branch(su,sd,S,false);
    const float weights[N]={0.75f,1.75f};
    for(int k=0;k<N;++k) { auto y=branch(ups[k],downs[k],H,true); for(int i=0;i<E;++i) want[i]+=weights[k]*y[i]; }
    Device dx(E*sizeof(float)),dy(E*sizeof(float)),dsm(S*sizeof(float)),dem(H*sizeof(float)),deo(E*sizeof(float));
    Device dsu(su.size()),dsd(sd.size()),du0(ups[0].size()),du1(ups[1].size()),dd0(downs[0].size()),dd1(downs[1].size());
    auto put=[](void* dst,const auto& v) { check(hipMemcpy(dst,v.data(),v.size()*sizeof(v[0]),hipMemcpyHostToDevice)); };
    put(dx.p,x); put(dsu.p,su); put(dsd.p,sd); put(du0.p,ups[0]); put(du1.p,ups[1]); put(dd0.p,downs[0]); put(dd1.p,downs[1]);
    nh::ExpertView selected[N]={{static_cast<std::uint8_t*>(du0.p),static_cast<std::uint8_t*>(dd0.p),weights[0]},
                                {static_cast<std::uint8_t*>(du1.p),static_cast<std::uint8_t*>(dd1.p),weights[1]}};
    check(nh::selected_moe(static_cast<float*>(dx.p),static_cast<float*>(dy.p),E,H,S,
          static_cast<std::uint8_t*>(dsu.p),static_cast<std::uint8_t*>(dsd.p),selected,N,
          static_cast<float*>(dsm.p),static_cast<float*>(dem.p),static_cast<float*>(deo.p),nullptr));
    check(hipDeviceSynchronize()); std::vector<float> got(E);
    check(hipMemcpy(got.data(),dy.p,E*sizeof(float),hipMemcpyDeviceToHost));
    for(int i=0;i<E;++i) if(!std::isfinite(got[i]) || std::abs(got[i]-want[i])>1e-3f*(1.f+std::abs(want[i]))) {
        std::cerr<<"MoE element "<<i<<" GPU="<<got[i]<<" CPU="<<want[i]<<'\n'; std::exit(1);
    }
    nh::HostExpert host[N];
    for(int k=0;k<N;++k) host[k]={{ups[k].data(),ups[k].size()},
                                   {downs[k].data(),downs[k].size()},weights[k]};
    nh::StagedMoe staged;
    check(staged.stage(E,H,S,{su.data(),su.size()},{sd.data(),sd.size()},host,N));
    check(staged.run(static_cast<float*>(dx.p),static_cast<float*>(dy.p),static_cast<float*>(dsm.p),
                     static_cast<float*>(dem.p),static_cast<float*>(deo.p),nullptr));
    check(hipMemcpy(got.data(),dy.p,E*sizeof(float),hipMemcpyDeviceToHost));
    for(int i=0;i<E;++i) if(!std::isfinite(got[i]) || std::abs(got[i]-want[i])>1e-3f*(1.f+std::abs(want[i]))) {
        std::cerr<<"Staged MoE element "<<i<<" GPU="<<got[i]<<" CPU="<<want[i]<<'\n'; std::exit(1);
    }
}
// Six separately allocated selected experts at the observed Lightning widths.
// Sparse synthetic weights make the expected result analytically checkable;
// this tests composition and sizing, not dense numerical parity or routing.
static void moe_lightning_sparse() {
    constexpr int E=2688,H=1856,S=3712,N=6;
    auto bytes=[](int rows,int cols,bool q4) { return size_t(rows)*size_t(cols/32)*(q4?18:34); };
    auto zero_matrix=[&](int rows,int cols,bool q4) {
        return std::vector<std::uint8_t>(bytes(rows,cols,q4),0);
    };
    auto shared_up=zero_matrix(S,E,false),shared_down=zero_matrix(E,S,false);
    // First shared-up row is all ones; shared-down output zero takes its first value.
    for(int j=0;j<E/32;++j) {
        auto* b=shared_up.data()+size_t(j)*34; b[1]=0x3c;
        std::fill(b+2,b+34,std::uint8_t(1));
    }
    shared_down[1]=0x3c; shared_down[2]=1;
    std::vector<float> x(E,1.f/float(E));
    Device dx(x.size()*sizeof(float)),dy(E*sizeof(float)),dsm(S*sizeof(float)),dem(H*sizeof(float)),deo(E*sizeof(float));
    Device dsu(shared_up.size()),dsd(shared_down.size());
    auto put=[](void* dst,const auto& v) { check(hipMemcpy(dst,v.data(),v.size()*sizeof(v[0]),hipMemcpyHostToDevice)); };
    put(dx.p,x); put(dsu.p,shared_up); put(dsd.p,shared_down);
    std::vector<std::unique_ptr<Device>> ups,downs;
    std::vector<nh::ExpertView> selected;
    float weight_sum=0.f;
    for(int i=0;i<N;++i) {
        auto up=zero_matrix(H,E,true),down=zero_matrix(E,H,true);
        // Only row zero has nonzero scale. Odd experts have a negative up
        // result and must vanish under ReLU²; the others contribute.
        for(int j=0;j<E/32;++j) {
            auto* b=up.data()+size_t(j)*18; b[1]=0x3c;
            std::fill(b+2,b+18,std::uint8_t(i%2?0x77:0x99));
        }
        down[1]=0x3c; down[2]=0x89; std::fill(down.begin()+3,down.begin()+18,std::uint8_t(0x88));
        ups.emplace_back(new Device(up.size())); downs.emplace_back(new Device(down.size()));
        put(ups.back()->p,up); put(downs.back()->p,down);
        float w=float(i+1)/10.f; if(i%2==0) weight_sum+=w;
        selected.push_back({static_cast<std::uint8_t*>(ups.back()->p),
                            static_cast<std::uint8_t*>(downs.back()->p),w});
    }
    check(nh::selected_moe(static_cast<float*>(dx.p),static_cast<float*>(dy.p),E,H,S,
          static_cast<std::uint8_t*>(dsu.p),static_cast<std::uint8_t*>(dsd.p),selected.data(),N,
          static_cast<float*>(dsm.p),static_cast<float*>(dem.p),static_cast<float*>(deo.p),nullptr));
    check(hipDeviceSynchronize()); std::vector<float> got(E);
    check(hipMemcpy(got.data(),dy.p,E*sizeof(float),hipMemcpyDeviceToHost));
    if(!std::isfinite(got[0]) || std::abs(got[0]-(1.f+weight_sum))>0.002f) {
        std::cerr<<"Full-shape sparse MoE GPU="<<got[0]<<" expected="<<(1.f+weight_sum)<<'\n'; std::exit(1);
    }
    for(int i=1;i<E;++i) if(!std::isfinite(got[i]) || got[i]!=0.f) {
        std::cerr<<"Full-shape sparse MoE unexpected output at "<<i<<'\n'; std::exit(1);
    }
    // Independent cache path: same synthetic matrices through a host plan,
    // using two synthetic layers followed by a repeated resident layer.
    auto positive=zero_matrix(H,E,true),negative=zero_matrix(H,E,true),down=zero_matrix(E,H,true);
    for(int j=0;j<E/32;++j) {
        auto* p=positive.data()+size_t(j)*18; p[1]=0x3c; std::fill(p+2,p+18,std::uint8_t(0x99));
        auto* n=negative.data()+size_t(j)*18; n[1]=0x3c; std::fill(n+2,n+18,std::uint8_t(0x77));
    }
    down[1]=0x3c; down[2]=0x89; std::fill(down.begin()+3,down.begin()+18,std::uint8_t(0x88));
    restrata::nemotron::MoePlan plan{1,&shared_up,{shared_up.data(),shared_up.size()},
                                    {shared_down.data(),shared_down.size()},{}};
    for(int i=0;i<N;++i) {
        const auto& up=i%2?negative:positive;
        plan.experts.push_back({{size_t(i),float(i+1)/10.f},{up.data(),up.size()},{down.data(),down.size()}});
    }
    nh::CachedMoe cache(12,2); check(cache.allocate());
    for(int turn=0;turn<3;++turn) {
        const int layer=turn==1?3:1;
        // Third turn hits the resident matrix but changes its routing weight.
        if(turn==2) plan.experts[0].selection.weight=0.f;
        const float expected=1.f+weight_sum-(turn==2?0.1f:0.f);
        plan.layer=layer; // same synthetic payload intentionally used for both layers
        check(cache.stage(plan));
        check(cache.run(static_cast<float*>(dx.p),static_cast<float*>(dy.p),static_cast<float*>(dsm.p),
                        static_cast<float*>(dem.p),static_cast<float*>(deo.p),nullptr));
        check(hipMemcpy(got.data(),dy.p,E*sizeof(float),hipMemcpyDeviceToHost));
        if(!std::isfinite(got[0]) || std::abs(got[0]-expected)>0.002f) {
            std::cerr<<"Cached sparse MoE GPU="<<got[0]<<" expected="<<expected<<'\n'; std::exit(1);
        }
        for(int i=1;i<E;++i) if(!std::isfinite(got[i]) || got[i]!=0.f) std::exit(1);
    }
    // A separate synthetic cache sees a NaN scale and must reject the full
    // output and poison itself, rather than letting a bad token continue.
    auto invalid_shared=shared_up; invalid_shared[0]=0; invalid_shared[1]=0x7e;
    auto bad_plan=plan; bad_plan.owner=&invalid_shared; bad_plan.layer=1;
    bad_plan.shared_up={invalid_shared.data(),invalid_shared.size()};
    nh::CachedMoe nan_cache(6); check(nan_cache.allocate());
    check(nan_cache.stage(bad_plan));
    if(nan_cache.run(static_cast<float*>(dx.p),static_cast<float*>(dy.p),static_cast<float*>(dsm.p),
                     static_cast<float*>(dem.p),static_cast<float*>(deo.p),nullptr)!=hipErrorUnknown)
        { std::cerr<<"Cached MoE did not reject nonfinite output\n"; std::exit(1); }
    if(nan_cache.stage(bad_plan)!=hipErrorInvalidValue) std::exit(1);
}
// Optional fixture-only integration check: a sparse, generated GGUF is
// required. It tests routing + cache + kernels, not complete-model inference.
static void runner_fixture(const char* path) {
    restrata::nemotron::WeightsView weights(path);
    std::vector<float> input(2688,1.f), out(2688);
    auto serial=[](size_t n,const auto& fn) { for(size_t i=0;i<n;++i) fn(i); };
    const auto cpu_start=std::chrono::steady_clock::now();
    auto want=restrata::nemotron::stream_moe_parallel(weights,1,input,serial);
    const auto cpu_ms=std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now()-cpu_start).count();
    std::cout << "[INFO] fixture CPU reference elapsed_ms=" << cpu_ms << " rows=" << want.size() << std::endl;
    if(!std::isfinite(want[0]) || std::abs(want[0])<0.01f) {
        std::cerr<<"fixture must have a nonzero expected output at row zero\n"; std::exit(1);
    }
    Device dx(input.size()*sizeof(float)),dy(out.size()*sizeof(float));
    check(hipMemcpy(dx.p,input.data(),input.size()*sizeof(float),hipMemcpyHostToDevice));
    nh::MoeRunner runner(weights,6); check(runner.allocate());
    for(int turn=0;turn<2;++turn) {
        const auto start=std::chrono::steady_clock::now();
        check(runner.run(1,static_cast<float*>(dx.p),static_cast<float*>(dy.p),nullptr,serial));
        check(hipMemcpy(out.data(),dy.p,out.size()*sizeof(float),hipMemcpyDeviceToHost));
        float max_abs=0.f;
        for(size_t i=0;i<out.size();++i) {
            if(!std::isfinite(out[i]) || !std::isfinite(want[i]) ||
               std::abs(out[i]-want[i])>0.002f*(1.f+std::abs(want[i]))) {
                std::cerr<<"runner row "<<i<<" GPU="<<out[i]<<" CPU="<<want[i]<<'\n'; std::exit(1);
            }
            max_abs=std::max(max_abs,std::abs(out[i]-want[i]));
        }
        const auto ms=std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now()-start).count();
        std::cout << "[PASS] fixture iteration=" << (turn+1) << " path=" << (turn==0?"cache-miss":"cache-hit")
                  << " max_abs=" << max_abs << " checked_rows=" << out.size() << " elapsed_ms=" << ms << std::endl;
    }
    std::cout<<"Synthetic GGUF runner vs CPU (miss and hit): OK\n";
}
int main(int argc,char** argv) {
    if(argc!=1 && (argc!=3 || std::string(argv[1])!="--fixture")) {
        std::cerr<<"usage: "<<argv[0]<<" [--fixture synthetic.gguf]\n"; return 2;
    }
    std::cout << "[INFO] synthetic GPU test, not a model benchmark" << std::endl;
    gpu_test_log("start");
    if(nh::matvec(nullptr,nullptr,nullptr,1,32,true,false,nullptr)!=hipErrorInvalidValue) return 1;
    run(13,256,true); run(13,256,false);
    // Full observed routed-up and shared-up dimensions, synthetic weights.
    run(1856,2688,true); run(3712,2688,false);
    std::cout << "[RUN] NaN propagation through matvec" << std::endl;
    nan_scale();
    std::cout << "[PASS] NaN propagation (with and without ReLU²)" << std::endl;
    std::cout << "[RUN] toy shared + two routed experts vs CPU" << std::endl;
    moe_toy();
    std::cout << "[PASS] toy shared + two routed experts vs CPU" << std::endl;
    std::cout << "[RUN] sparse full-shape MoE and cache (embedding=2688, routed=1856, shared=3712, experts=6)" << std::endl;
    moe_lightning_sparse();
    std::cout << "[PASS] sparse full-shape MoE, cache reuse and nonfinite rejection" << std::endl;
    if(argc==3) { std::cout << "[RUN] synthetic GGUF routing + GPU runner vs CPU" << std::endl; runner_fixture(argv[2]); }
    gpu_test_log("end");
    std::cout<<"Synthetic Nemotron Q4_0/Q8_0 HIP matvec vs CPU: OK; no real model tested\n";
}
