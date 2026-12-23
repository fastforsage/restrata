// Read-only native preflight; not an inference program.
#include "../poly-nemotron/layout.hpp"
#include <exception>
#include <iostream>
int main(int argc,char** argv) {
    if(argc!=2) { std::cerr << "usage: nemotron-layout-native MODEL.gguf\n"; return 2; }
    try {
        strata::GgufFile gg(argv[1]); auto layout=restrata::nemotron::validate_layout(gg);
        int m=0, e=0, a=0;
        for(auto block:layout.blocks) {
            if(block==restrata::nemotron::BlockKind::Mamba) ++m;
            else if(block==restrata::nemotron::BlockKind::Moe) ++e;
            else ++a;
        }
        std::cout << "Nemotron header OK: " << layout.tensors << " tensors, Mamba=" << m
                  << " MoE=" << e << " attention=" << a << " (payload and inference unverified)\n";
    } catch(const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
