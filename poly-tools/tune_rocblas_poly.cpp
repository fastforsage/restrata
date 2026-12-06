// poly-tools/tune_rocblas_poly.cpp - restrata §9.7: таблица rocBLAS-решений для FP32-GEMM strata-poly.
//
// poly (gfx906) гоняет плотные проекции и индексер через cublasSgemm/cublasSgemmStridedBatched — это hipBLAS,
// solution-индекс туда не пробрасывается. Порт (фаза B) заменит горячие вызовы на rocblas_gemm_ex с выбором
// решения из таблицы, которую пишет этот тюнер. Формат — как в tools/hip/tune_rocblas.cpp апстрима, но под f32:
//
//   STRATA_POLY_ROCBLAS_TUNING_V1 <arch> <rocblas_version>
//   f32 <opA> <opB> <m> <n> <k> <solution|default>   # решение валидно только для этой архитектуры и этой сборки rocBLAS
//
// Тюнер же — ГЕЙТ фазы 0: его stdout печатает, сколько решений есть на форме и какой разброс (gain). Если
// gain на всех формах ~1.0 — §9.7 на этой карте не даёт ничего и порт не делается.
//
// Запуск (бинарь в образе restrata):  ./poly-tune.sh
// Ручная сборка:  clang++ -O2 -std=c++17 -o tune_rocblas_poly poly-tools/tune_rocblas_poly.cpp \
//                   -I$ROCM_PATH/include -L$ROCM_PATH/lib -lrocblas -lamdhip64
//
// Формы по умолчанию: (m,k) плотных проекций/индексера × бакеты строк-токенов {256,1024,4096};
// точные формы модели — --case T,N,M,N,K ( STRATA_POLY_GEMM_VERBOSE в фазе B выдаст точный список).
#define ROCBLAS_BETA_FEATURES_API
#include <hip/hip_runtime.h>
#include <rocblas/rocblas.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <limits>
#include <random>
#include <string>
#include <vector>

namespace {
#define HIP_CHECK(call) do { const hipError_t e = (call); if (e != hipSuccess) { \
    std::fprintf(stderr, "HIP %s:%d: %s: %s\n", __FILE__, __LINE__, #call, hipGetErrorString(e)); std::exit(2); } } while (0)
#define RB_CHECK(call) do { const rocblas_status e = (call); if (e != rocblas_status_success) { \
    std::fprintf(stderr, "rocBLAS %s:%d: %s: status=%d\n", __FILE__, __LINE__, #call, (int) e); std::exit(2); } } while (0)

struct Buffer {
    void* p = nullptr;
    explicit Buffer(size_t bytes) { if (bytes) HIP_CHECK(hipMalloc(&p, bytes)); }
    ~Buffer() { if (p) (void) hipFree(p); }
    Buffer(const Buffer&) = delete;
    Buffer& operator=(const Buffer&) = delete;
};

// opA/opB — как в cublas-вызовах poly (T,N у проекций и индексера); n = строки (токены) — бакет, как T у апстрима.
struct Shape { char ta, tb; int m, n, k; };
struct Options {
    std::vector<Shape> shapes;
    std::vector<int> rows{256, 1024, 4096};
    std::string tuning_out;
    double min_gain = 1.05;
    bool explicit_shapes = false;
};
struct Err { double rel_l2 = 0, max_abs = 0; bool finite = true, ok = true; size_t padding_writes = 0; };
struct Row { Shape s; bool tuned; int solution; float default_ms, best_ms; };

constexpr int WARMUPS = 2, REPS = 3, TOP = 8;
const float CANARY = [] {                       // наибольшее конечное f32: не бывает результатом умножения ±1
    const uint32_t bits = 0x7F7FFFFFu; float f; std::memcpy(&f, &bits, 4); return f;
}();

// f32-пересопоставление сумм: другие ядра складывают K слагаемых в другом порядке — допуск на это.
constexpr double MAX_REL_L2 = 1e-3, MAX_ABS = 0.05;

rocblas_operation op_of(char c) {
    return (c == 'T' || c == 't') ? rocblas_operation_transpose : rocblas_operation_none;
}

std::vector<std::string> csv(const std::string& s) {
    std::vector<std::string> out; size_t b = 0;
    for (;;) {
        const size_t p = s.find(',', b);
        out.push_back(s.substr(b, p == std::string::npos ? std::string::npos : p - b));
        if (p == std::string::npos) return out;
        b = p + 1;
    }
}
int positive(const std::string& s, const char* label) {
    char* e = nullptr; const long v = std::strtol(s.c_str(), &e, 10);
    if (s.empty() || !e || *e || v < 1 || v > std::numeric_limits<int>::max()) {
        std::fprintf(stderr, "invalid %s: %s\n", label, s.c_str()); std::exit(2);
    }
    return (int) v;
}
void usage(const char* p) {
    std::printf("Usage: %s [--case T,N,M,N,K]... [--rows N1,N2,...] [--min-gain 1.05] [--tuning-out PATH]\n", p);
    std::printf("  --case opA,opB,m,n,k  (например T,N,6144,1024,2560); по умолчанию — сетка (m,k) x строки {256,1024,4096}\n");
}
Options options(int argc, char** argv) {
    Options o;
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        auto next = [&]() -> std::string {
            if (i + 1 >= argc) { std::fprintf(stderr, "missing option value\n"); std::exit(2); }
            return argv[++i];
        };
        if (a == "-h" || a == "--help") { usage(argv[0]); std::exit(0); }
        else if (a == "--case") {
            const auto f = csv(next());
            if (f.size() != 5) { std::fprintf(stderr, "--case expects opA,opB,m,n,k\n"); std::exit(2); }
            if (f[0].size() != 1 || f[1].size() != 1) { std::fprintf(stderr, "--case: opA/opB — одна буква T или N\n"); std::exit(2); }
            Shape s{f[0][0], f[1][0], positive(f[2], "m"), positive(f[3], "n"), positive(f[4], "k")};
            o.shapes.push_back(s); o.explicit_shapes = true;
        } else if (a == "--rows") {
            o.rows.clear();
            for (const auto& x : csv(next())) o.rows.push_back(positive(x, "row bucket"));
        } else if (a == "--min-gain") { o.min_gain = std::atof(next().c_str()); if (o.min_gain < 1.0) o.min_gain = 1.0; }
        else if (a == "--tuning-out") o.tuning_out = next();
        else { std::fprintf(stderr, "unknown option: %s\n", a.c_str()); usage(argv[0]); std::exit(2); }
    }
    if (!o.explicit_shapes) {
        // (m,k) плотных проекций и индексера, какие встречались у poly (kernels.cu:3559/:3900); строки — бакеты
        // токенов. Точные размеры модели — --case (фаза B добавит STRATA_POLY_GEMM_VERBOSE для их списка).
        const int mk[][2] = {{6144, 2560}, {2560, 6144}, {2560, 2560}, {10240, 2560},
                             {4096, 4096}, {128, 2560}, {64, 2560}};
        for (const auto& p : mk) for (int n : o.rows) o.shapes.push_back({'T', 'N', p[0], n, p[1]});
    }
    return o;
}

float time_ms(hipStream_t stream, hipEvent_t a, hipEvent_t b, const std::function<rocblas_status()>& f, int reps,
              bool& ok) {
    HIP_CHECK(hipEventRecord(a, stream));
    for (int i = 0; i < reps; ++i) if (f() != rocblas_status_success) { ok = false; return 0; }
    HIP_CHECK(hipEventRecord(b, stream));
    HIP_CHECK(hipEventSynchronize(b));
    float ms = 0; HIP_CHECK(hipEventElapsedTime(&ms, a, b));
    ok = true;
    return ms / reps;
}

// выход кандидата против дефолтного ядра по m x n; хвост ldc-m должен остаться канарейкой
Err compare(const std::vector<float>& ref, const std::vector<float>& got, const Shape& s, int ldc) {
    Err e; long double d2 = 0, r2 = 0; float max_ref = 0;
    for (int col = 0; col < s.n; ++col) {
        for (int row = 0; row < s.m; ++row) {
            const float r = ref[col * ldc + row], g = got[col * ldc + row];
            if (!std::isfinite(r) || !std::isfinite(g)) { e.finite = false; continue; }
            const double d = (double) g - r;
            d2 += (long double) d * d; r2 += (long double) r * r;
            e.max_abs = std::max(e.max_abs, std::abs(d)); max_ref = std::max(max_ref, std::abs(r));
        }
        for (int row = s.m; row < ldc; ++row) if (got[col * ldc + row] != CANARY) ++e.padding_writes;
    }
    e.rel_l2 = std::sqrt((double) (d2 / std::max(r2, 1e-300L)));
    e.ok = e.finite && e.padding_writes == 0 && e.rel_l2 <= MAX_REL_L2 && e.max_abs <= MAX_ABS;
    (void) max_ref;
    return e;
}
}  // namespace

int main(int argc, char** argv) {
    const Options o = options(argc, argv);
    rocblas_handle h; RB_CHECK(rocblas_create_handle(&h));
    hipStream_t stream; HIP_CHECK(hipStreamCreateWithFlags(&stream, hipStreamNonBlocking));
    RB_CHECK(rocblas_set_stream(h, stream));
    char ver[128] = {0}; RB_CHECK(rocblas_get_version_string(ver, sizeof ver));
    int device = 0; hipDeviceProp_t prop{};
    HIP_CHECK(hipGetDevice(&device)); HIP_CHECK(hipGetDeviceProperties(&prop, device));
    std::string arch(prop.gcnArchName); if (const auto c = arch.find(':'); c != std::string::npos) arch.resize(c);
    std::printf("meta device_arch=%s rocblas_version=%s shapes=%zu min_gain=%.3f\n", arch.c_str(), ver, o.shapes.size(), o.min_gain);
    hipEvent_t ea, eb; HIP_CHECK(hipEventCreate(&ea)); HIP_CHECK(hipEventCreate(&eb));

    std::vector<Row> rows;
    for (size_t ci = 0; ci < o.shapes.size(); ++ci) {
        const Shape& s = o.shapes[ci];
        const size_t na = (size_t) s.m * s.k, nb = (size_t) s.k * s.n, ldc = (size_t) s.m + 64, nc = ldc * s.n;
        std::vector<float> ha(na), hb(nb), canary(nc, CANARY);
        std::mt19937 rng(0x5A17C3u + (uint32_t) ci * 0x10001u);
        std::uniform_real_distribution<float> dist(-1.0f, 1.0f);
        for (auto& x : ha) x = dist(rng);
        for (auto& x : hb) x = dist(rng);
        Buffer da(na * 4), db(nb * 4), dc(nc * 4);
        HIP_CHECK(hipMemcpy(da.p, ha.data(), na * 4, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(db.p, hb.data(), nb * 4, hipMemcpyHostToDevice));
        const float alpha = 1.0f, beta = 0.0f;
        // та же форма, что у cublas-вызова poly: op(A) x op(B) = C[m x n]
        auto gemm = [&](rocblas_gemm_algo algo, int32_t sol) {
            // A хранится k x m (opA=T), B — k x n (opB=N): lda = ldb = k, как в cublas-вызовах poly
            return rocblas_gemm_ex(h, op_of(s.ta), op_of(s.tb), s.m, s.n, s.k, &alpha,
                                   da.p, rocblas_datatype_f32_r, s.k, db.p, rocblas_datatype_f32_r, s.k, &beta,
                                   dc.p, rocblas_datatype_f32_r, (int) ldc, dc.p, rocblas_datatype_f32_r, (int) ldc,
                                   rocblas_datatype_f32_r, algo, sol, 0);
        };
        bool ok = true;
        HIP_CHECK(hipMemcpy(dc.p, canary.data(), nc * 4, hipMemcpyHostToDevice));
        for (int i = 0; i < WARMUPS; ++i) RB_CHECK(gemm(rocblas_gemm_algo_standard, 0));
        const float default_ms = time_ms(stream, ea, eb, [&] { return gemm(rocblas_gemm_algo_standard, 0); }, REPS, ok);
        HIP_CHECK(hipDeviceSynchronize());
        std::vector<float> ref(nc);
        HIP_CHECK(hipMemcpy(ref.data(), dc.p, nc * 4, hipMemcpyDeviceToHost));
        const Err self = compare(ref, ref, s, (int) ldc);
        std::printf("case opA=%c opB=%c m=%d n=%d k=%d default_ms=%.4f default_padding_writes=%zu\n",
                    s.ta, s.tb, s.m, s.n, s.k, default_ms, self.padding_writes);

        rocblas_int count = 0;
        auto solutions = [&](rocblas_int* list, rocblas_int* n) {
            return rocblas_gemm_ex_get_solutions(h, op_of(s.ta), op_of(s.tb), s.m, s.n, s.k,
                                                 &alpha, da.p, rocblas_datatype_f32_r, s.k,
                                                 db.p, rocblas_datatype_f32_r, s.k, &beta,
                                                 dc.p, rocblas_datatype_f32_r, (int) ldc,
                                                 dc.p, rocblas_datatype_f32_r, (int) ldc,
                                                 rocblas_datatype_f32_r,
                                                 rocblas_gemm_algo_solution_index, 0, list, n);
        };
        if (solutions(nullptr, &count) != rocblas_status_success || count <= 0) {
            std::printf("no_solutions opA=%c opB=%c m=%d n=%d k=%d\n", s.ta, s.tb, s.m, s.n, s.k);
            continue;
        }
        std::vector<rocblas_int> ids(count);
        RB_CHECK(solutions(ids.data(), &count));
        // проход 1: по одному замеру; проход 2: ТОП-8 — полный замер и проверка вывода
        std::vector<std::pair<float, rocblas_int>> quick;
        for (rocblas_int id : ids) {
            if (gemm(rocblas_gemm_algo_solution_index, id) != rocblas_status_success) continue;
            const float ms = time_ms(stream, ea, eb, [&] { return gemm(rocblas_gemm_algo_solution_index, id); }, 1, ok);
            if (ok) quick.push_back({ms, id});
        }
        std::sort(quick.begin(), quick.end());
        rocblas_int best = 0; float best_ms = std::numeric_limits<float>::infinity();
        for (size_t i = 0; i < quick.size() && i < TOP; ++i) {
            const rocblas_int id = quick[i].second;
            HIP_CHECK(hipMemcpy(dc.p, canary.data(), nc * 4, hipMemcpyHostToDevice));
            for (int w = 0; w < WARMUPS; ++w) if (gemm(rocblas_gemm_algo_solution_index, id) != rocblas_status_success) { ok = false; break; }
            if (!ok) continue;
            const float ms = time_ms(stream, ea, eb, [&] { return gemm(rocblas_gemm_algo_solution_index, id); }, REPS, ok);
            if (!ok) continue;
            HIP_CHECK(hipDeviceSynchronize());
            std::vector<float> got(nc);
            HIP_CHECK(hipMemcpy(got.data(), dc.p, nc * 4, hipMemcpyDeviceToHost));
            Err e = compare(ref, got, s, (int) ldc);
            // движок применяет строку к соседним бакетам: решение должно принимать и соседний размер строк
            bool accepts_neighbors = true;
            for (int nn : {s.n - 1, s.n - 37, s.n - 63, s.n / 2 + 1}) {
                if (nn < 1) continue;
                const rocblas_status st = rocblas_gemm_ex(
                    h, op_of(s.ta), op_of(s.tb), s.m, nn, s.k, &alpha,
                    da.p, rocblas_datatype_f32_r, s.k, db.p, rocblas_datatype_f32_r, s.k, &beta,
                    dc.p, rocblas_datatype_f32_r, (int) ldc, dc.p, rocblas_datatype_f32_r, (int) ldc,
                    rocblas_datatype_f32_r, rocblas_gemm_algo_solution_index, id, 0);
                if (st != rocblas_status_success) { accepts_neighbors = false; break; }
            }
            HIP_CHECK(hipDeviceSynchronize());
            e.ok = e.ok && accepts_neighbors;
            std::printf("  solution=%d ms=%.4f gain=%.2f relative_l2=%.3g max_abs=%.3g padding_writes=%zu %s%s\n",
                        (int) id, ms, default_ms / ms, e.rel_l2, e.max_abs, e.padding_writes, e.ok ? "ok" : "REJECT",
                        accepts_neighbors ? "" : " (refuses a smaller n)");
            if (e.ok && ms < best_ms) { best = id; best_ms = ms; }
        }
        if (std::isfinite(best_ms) && default_ms / best_ms >= o.min_gain) {
            std::printf("best opA=%c opB=%c m=%d n=%d k=%d solution=%d ms=%.4f default_ms=%.4f gain=%.2f\n",
                        s.ta, s.tb, s.m, s.n, s.k, (int) best, best_ms, default_ms, default_ms / best_ms);
            rows.push_back({s, true, (int) best, default_ms, best_ms});
        } else {
            // default-строка тоже пишется: соседний бакет не должен протащить решение туда, где лучшим был дефолт
            std::printf("keep_default opA=%c opB=%c m=%d n=%d k=%d (%zu solutions; best %.4f ms vs default %.4f)\n",
                        s.ta, s.tb, s.m, s.n, s.k, quick.size(),
                        std::isfinite(best_ms) ? best_ms : 0.f, default_ms);
            rows.push_back({s, false, 0, default_ms, best_ms});
        }
    }

    if (!o.tuning_out.empty()) {
        std::ofstream f(o.tuning_out);
        if (!f) { std::fprintf(stderr, "cannot write tuning output: %s\n", o.tuning_out.c_str()); return 2; }
        f << "# rocBLAS solution indices for strata-poly's FP32 GEMMs; valid for this architecture and rocBLAS build only\n";
        f << "# rows: opA opB m n k solution   (solution: index, or `default` where rocBLAS's own pick measured best)\n";
        f << "STRATA_POLY_ROCBLAS_TUNING_V1 " << arch << " " << ver << "\n";
        size_t tuned = 0;
        for (const auto& r : rows) {
            f << "f32 " << r.s.ta << " " << r.s.tb << " " << r.s.m << " " << r.s.n << " " << r.s.k << " ";
            if (r.tuned) { f << r.solution << "   # " << r.default_ms << " ms -> " << r.best_ms << " ms\n"; ++tuned; }
            else f << "default   # " << r.default_ms << " ms\n";
        }
        std::printf("wrote %zu rows (%zu with a solution) to %s\n", rows.size(), tuned, o.tuning_out.c_str());
    }
    HIP_CHECK(hipEventDestroy(ea)); HIP_CHECK(hipEventDestroy(eb));
    HIP_CHECK(hipStreamDestroy(stream)); RB_CHECK(rocblas_destroy_handle(h));
    return 0;
}
