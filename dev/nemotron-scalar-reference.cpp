// Deliberately slow CPU-only GGUF diagnostic. Not an inference server.
#include "../poly-nemotron/stream_model.hpp"
#include "nemotron-output-q8.hpp"
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <exception>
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
int main(int argc,char** argv) {
    if(argc!=4) { std::fprintf(stderr,"usage: %s MODEL.gguf TOKENS_CSV LOGIT_ROWS_CSV|all\n",argv[0]); return 2; }
    std::vector<int> tokens,rows;
    const bool all=std::string(argv[3])=="all";
    if(all) { rows.reserve(131072); for(int i=0;i<131072;++i) rows.push_back(i); }
    if(!parse(argv[2],8,tokens) || (!all && !parse(argv[3],32,rows))) {
        std::fprintf(stderr,"invalid tokens or rows (1..8 tokens, 1..32 rows, IDs 0..131071)\n"); return 2;
    }
    try {
        restrata::nemotron::WeightsView weights(argv[1]);
        restrata::nemotron::StreamModel model(weights,128);
        for(int pass=0;pass<2;pass++) {
            if(pass) model.reset();
            for(size_t pos=0;pos<tokens.size();pos++) {
                restrata::nemotron::StreamModel::Trace trace;
                if(std::getenv("NEMOTRON_TRACE")) trace=[pass,pos](size_t layer,const std::vector<float>& v) {
                    std::fprintf(stderr,"TRACE %d %zu %zu %.9g %.9g\n",pass,pos,layer,double(v[0]),double(v[1]));
                };
                // Diagnostic isolation of ggml's Q8_0 output-matmul input.
                // Does not quantize the trunk's other matmul activations.
                restrata::nemotron::StreamModel::OutputTransform output_transform;
                if(std::getenv("NEMOTRON_OUTPUT_Q8")) output_transform=nemotron_output_q8;
                auto logits=model.step(tokens[pos],rows,trace,output_transform);
                for(size_t i=0;i<rows.size();i++)
                    std::printf("LOGIT %d %zu %d %d %.9g\n",pass,pos,tokens[pos],rows[i],double(logits[i]));
                std::fflush(stdout);
            }
        }
    } catch(const std::exception& e) {
        std::fprintf(stderr,"Nemotron scalar oracle: %s\n",e.what()); return 1;
    }
}
