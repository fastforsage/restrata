// CPU-only comparison driver for the exact llama.cpp revision vendored by PolyStrata.
// Evaluates a fixed sequence one token at a time and prints next-token probabilities.
#include "llama.h"
#include "ggml-backend.h"
#include <cstring>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <numeric>
#include <vector>

static bool trace_node(ggml_tensor * t, bool ask, void * data) {
    const char * names[] = {"attn_norm-", "mamba_proj-", "mamba_conv-", "mamba2_y_add_d-",
                            "mamba_norm-", "mamba_out-", "attn_out-", "ffn_inp-", "ffn_norm-", "l_out-"};
    const char * stage = nullptr;
    int layer = -1;
    for (const char * name : names) {
        size_t len = std::strlen(name);
        if (std::strncmp(t->name, name, len) == 0) {
            char * end = nullptr;
            long value = std::strtol(t->name + len, &end, 10);
            if (end != t->name + len && *end == '\0' && value >= 0 && value < 40) {
                stage = name; layer = int(value);
            }
            break;
        }
    }
    if (!stage || t->type != GGML_TYPE_F32 || !ggml_is_contiguous(t)) return !ask;
    const auto count = ggml_nelements(t);
    if (count != 4096 && count != 8192 && count != 8448 && count != 16768) return !ask;
    if (ask) return true;
    std::vector<float> v(size_t(count), 0.f);
    ggml_backend_tensor_get(t, v.data(), 0, v.size() * sizeof(float));
    std::fprintf(stderr, "GRANITE_TRACE %d %d %.*s", *static_cast<int *>(data), layer,
                 int(std::strlen(stage) - 1), stage);
    for (float x : v) std::fprintf(stderr, " %.9g", x);
    std::fprintf(stderr, "\n");
    return true;
}

int main(int argc, char ** argv) {
    if (argc != 2 && argc != 4) { std::fprintf(stderr, "usage: %s MODEL.gguf [--greedy COUNT]\n", argv[0]); return 2; }
    int greedy_count = 0;
    std::vector<llama_token> prompt_ids;
    if (argc == 4 && std::strcmp(argv[2], "--prompt-ids") == 0) {
        const char *p = argv[3];
        while (*p) {
            char *end = nullptr;
            long value = std::strtol(p, &end, 10);
            if (end == p || value < 0 || value > 2147483647L || (*end && *end != ',')) {
                std::fprintf(stderr, "invalid prompt token list\n"); return 2;
            }
            prompt_ids.push_back(llama_token(value));
            if (!*end) break;
            p = end + 1;
            if (!*p) { std::fprintf(stderr, "empty prompt token\n"); return 2; }
        }
        if (prompt_ids.empty() || prompt_ids.size() > 120) {
            std::fprintf(stderr, "prompt must contain 1..120 tokens\n"); return 2;
        }
    } else if (argc == 4) {
        char * end = nullptr;
        long value = std::strtol(argv[3], &end, 10);
        if (std::strcmp(argv[2], "--greedy") || end == argv[3] || *end || value < 1 || value > 64) {
            std::fprintf(stderr, "invalid --greedy count (1..64)\n"); return 2;
        }
        greedy_count = int(value);
    }
    llama_backend_init();
    auto mp = llama_model_default_params();
    mp.n_gpu_layers = 0;
    auto * model = llama_model_load_from_file(argv[1], mp);
    if (!model) { std::fprintf(stderr, "model load failed\n"); return 1; }
    int trace_pos = 0;
    auto cp = llama_context_default_params();
    const char * trace = std::getenv("RESTRATA_GRANITE_TRACE");
    if (trace && std::strcmp(trace, "1") == 0) { cp.cb_eval = trace_node; cp.cb_eval_user_data = &trace_pos; }
    cp.n_ctx = 128; cp.n_batch = 1; cp.n_ubatch = 1; cp.n_seq_max = 1;
    cp.n_threads = 8; cp.n_threads_batch = 8;
    auto * ctx = llama_init_from_model(model, cp);
    if (!ctx) { std::fprintf(stderr, "context creation failed\n"); llama_model_free(model); return 1; }
    int n = llama_vocab_n_tokens(llama_model_get_vocab(model));
    // The third token was chosen by the prototype following 1,2. The same
    // forced sequence lets us compare successive distributions even on mismatch.
    std::vector<llama_token> tokens = !prompt_ids.empty() ? prompt_ids :
        greedy_count ? std::vector<llama_token>{1, 2} : std::vector<llama_token>{1, 2, 345};
    std::vector<llama_token> generated;
    int rc = 0;
    for (size_t pos = 0; pos < tokens.size(); ++pos) {
        llama_token token = tokens[pos];
        if (token < 0 || token >= n || llama_decode(ctx, llama_batch_get_one(&token, 1)) != 0) {
            std::fprintf(stderr, "decode failed for token %d\n", int(token)); rc = 1; break;
        }
        if (!prompt_ids.empty() && pos + 1 != tokens.size()) continue;
        const float * logits = llama_get_logits_ith(ctx, -1);
        if (!logits || n < 10) { std::fprintf(stderr, "logits unavailable\n"); rc = 1; break; }
        std::vector<int> order(size_t(n), 0);
        std::iota(order.begin(), order.end(), 0);
        std::partial_sort(order.begin(), order.begin() + 10, order.end(),
                          [logits](int a, int b) { return logits[a] > logits[b]; });
        float top = logits[order[0]];
        if (!std::isfinite(top)) { std::fprintf(stderr, "non-finite logits\n"); rc = 1; break; }
        double sum = 0;
        for (int i = 0; i < n; ++i) {
            if (!std::isfinite(logits[i])) { rc = 1; break; }
            sum += std::exp(double(logits[i] - top));
        }
        if (rc) { std::fprintf(stderr, "non-finite logits\n"); break; }
        std::printf("after %d top", int(token));
        for (int i = 0; i < 10; ++i)
            std::printf(" %d:%.6g", order[i], std::exp(double(logits[order[i]] - top)) / sum);
        std::printf("\n"); std::fflush(stdout); ++trace_pos;
        if (greedy_count && pos >= 1) {
            llama_token next = order[0];
            generated.push_back(next);
            if ((int) generated.size() < greedy_count &&
                !llama_vocab_is_eog(llama_model_get_vocab(model), next)) tokens.push_back(next);
        }
    }
    if (!rc && greedy_count) {
        std::printf("greedy");
        for (auto token : generated) std::printf(" %d", int(token));
        std::printf("\n");
    }
    llama_free(ctx); llama_model_free(model); llama_backend_free(); return rc;
}
