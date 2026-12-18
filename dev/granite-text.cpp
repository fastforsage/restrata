// Offline diagnostic tokenizer/detokenizer, using the pinned llama.cpp vocabulary and chat template.
#include "llama.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <string>
#include <vector>

int main(int argc, char **argv) {
    if (argc != 4 || (std::strcmp(argv[2], "prompt") && std::strcmp(argv[2], "decode") &&
                      std::strcmp(argv[2], "encode") && std::strcmp(argv[2], "encode-special"))) {
        std::fprintf(stderr, "usage: granite-text MODEL prompt TEXT | MODEL decode ID,ID,...\n"); return 2;
    }
    llama_backend_init();
    auto mp = llama_model_default_params(); mp.vocab_only = true; mp.n_gpu_layers = 0;
    auto *model = llama_model_load_from_file(argv[1], mp);
    if (!model) { std::fprintf(stderr, "vocabulary load failed\n"); return 1; }
    const auto *vocab = llama_model_get_vocab(model);
    int rc = 0;
    if (!std::strcmp(argv[2], "encode") || !std::strcmp(argv[2], "encode-special")) {
        const int len = int(std::strlen(argv[3]));
        std::vector<llama_token> ids(size_t(len) * 2 + 32);
        int count = llama_tokenize(vocab, argv[3], len, ids.data(), int(ids.size()), false,
                                   !std::strcmp(argv[2], "encode-special"));
        if (count < 0) { std::fprintf(stderr, "tokenization failed: %d\n", count); rc = 1; }
        else { for (int i=0; i<count; ++i) std::printf("%s%d", i ? "," : "", int(ids[size_t(i)])); std::printf("\n"); }
    } else if (!std::strcmp(argv[2], "prompt")) {
        const char *tmpl = llama_model_chat_template(model, nullptr);
        if (!tmpl || !*tmpl) { std::fprintf(stderr, "model chat template missing\n"); rc = 1; }
        else {
            llama_chat_message message{"user", argv[3]};
            std::vector<char> formatted(std::strlen(argv[3]) * 8 + 4096);
            int n = llama_chat_apply_template(tmpl, &message, 1, true, formatted.data(), int(formatted.size()));
            if (n > int(formatted.size())) {
                formatted.resize(size_t(n) + 1);
                n = llama_chat_apply_template(tmpl, &message, 1, true, formatted.data(), int(formatted.size()));
            }
            if (n < 0 || n > int(formatted.size())) { std::fprintf(stderr, "unsupported chat template\n"); rc = 1; }
            else {
                std::vector<llama_token> ids(size_t(n) * 2 + 32);
                int count = llama_tokenize(vocab, formatted.data(), n, ids.data(), int(ids.size()), true, true);
                if (count <= 0) { std::fprintf(stderr, "tokenization failed: %d\n", count); rc = 1; }
                else { for (int i=0; i<count; ++i) std::printf("%s%d", i ? "," : "", int(ids[size_t(i)])); std::printf("\n"); }
            }
        }
    } else {
        std::vector<llama_token> ids;
        const char *p = argv[3];
        while (*p) {
            char *end = nullptr; long v = std::strtol(p, &end, 10);
            if (end == p || v < 0 || v >= llama_vocab_n_tokens(vocab) || (*end && *end != ',')) { rc = 1; break; }
            ids.push_back(llama_token(v)); p = *end ? end + 1 : end;
        }
        if (ids.empty()) rc = 1;
        if (!rc) {
            std::vector<char> out(ids.size() * 256 + 1024);
            int n = llama_detokenize(vocab, ids.data(), int(ids.size()), out.data(), int(out.size()), false, false);
            if (n < 0) { std::fprintf(stderr, "detokenize failed: %d\n", n); rc = 1; }
            else { std::fwrite(out.data(), 1, size_t(n), stdout); std::printf("\n"); }
        }
    }
    llama_model_free(model); llama_backend_free(); return rc;
}
