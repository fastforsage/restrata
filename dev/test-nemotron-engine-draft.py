#!/usr/bin/env python3
"""Compile-only host syntax check for the opt-in adapter draft.

The SYCL compatibility *headers* stand in for unavailable CUDA headers; there
is no link, HIP build, GPU runtime execution, or engine correctness test here.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
if len(sys.argv) != 2:
    raise SystemExit('usage: test-nemotron-engine-draft.py <PolyStrata checkout>')
engine = Path(sys.argv[1]).resolve() / 'engine'
source = (root/'poly-nemotron/nemotron.cpp').read_text()
patch = (root/'poly-granite.patch').read_text()
docker = (root/'Dockerfile').read_text()
assert 'RESTRATA_EXPERIMENTAL_NEMOTRON' in source
assert 'RESTRATA_EXPERIMENTAL_NEMOTRON' in patch
assert 'target_sources(strata-poly PRIVATE src/poly/nemotron.cpp)' in patch
assert re.search(r'make_unique\s*<\s*Nemotron\s*>', patch)
assert 'poly-nemotron/nemotron.cpp' in docker and 'nemotron_ref/' in docker
assert 'poly-nemotron-tokenizer.patch' in docker and 'poly-nemotron-registry.patch' in docker
assert '"nemotron_h_moe": "nemotron_h_moe"' in (root/'poly-nemotron-registry.patch').read_text()
assert 'B.ssm_norm=f32("ssm_norm.weight",512,8)' in source
for unsupported in ('opt_.basinkv', 'opt_.kv_resident!=0', 'opt_.kv_block_cache!=0',
                    'opt_.kv_stage_above!=0', 'opt_.vram_pool', 'opt_.all_logits', 'opt_.max_context>8192'):
    assert unsupported in source, unsupported
assert 'else if(!B.moe)' in source and 'nemotron_gpu_run(moe_runner_,il,xn_,ao_,st_)' in source
assert 'nemotron_gpu_destroy(moe_runner_)' in source
assert 'token_failure_.run([&]' in source
assert source.index('axpy(ao_,1.f,r_,n*n_embd_,true,st_)') < source.index('ck(cudaStreamSynchronize(cs(st_)), "Nemotron layer completion")') < source.index('}); // Earlier layers')
assert 'all_cached() && eager_full_kv()' in patch
assert 'virtual bool eager_full_kv() const { return true; }' in patch
assert '+constexpr uint32_t kPolyEngineAbiRev = 26;' in patch
assert 'bool eager_full_kv() const override { return false; }' in (root/'poly-nemotron/nemotron.hpp').read_text()
assert 'target_sources(strata-poly PRIVATE src/poly/nemotron_gpu.cu)' in patch
with tempfile.TemporaryDirectory() as tmp:
    target = Path(tmp)
    # The draft overrides a hook added by the engine patch. Keep this test
    # independent of whether the caller's checkout has already been patched.
    engine_header=(engine/'src/poly/engine.hpp').read_text()
    hook='    virtual bool eager_full_kv() const { return true; }\n'
    if hook not in engine_header:
        anchor="    /// Every expert of this engine's layers is in its cache.\n"
        assert engine_header.count(anchor)==1
        engine_header=engine_header.replace(anchor,hook+anchor)
    engine_header=engine_header.replace('constexpr uint32_t kPolyEngineAbiRev = 25;',
                                        'constexpr uint32_t kPolyEngineAbiRev = 26;')
    (target/'engine.hpp').write_text(engine_header)
    shutil.copyfile(engine/'src/poly/runtime.hpp',target/'runtime.hpp')
    for name in ('nemotron.cpp','nemotron.hpp','nemotron_gpu.hpp'):
        shutil.copyfile(root/'poly-nemotron'/name,target/name)
    shutil.copyfile(root/'poly-granite/granite_kernels.hpp',target/'granite_kernels.hpp')
    # New glibc exposes rsqrtf globally; the vendored SYCL host-only shim
    # declares a static namesake. Rename the unused helper in the *temporary*
    # syntax-check copy only; never patch the production HIP headers.
    compat=engine/'sycl/include/poly_compat'
    shutil.copyfile(compat/'cuda_runtime.h',target/'cuda_runtime.h')
    builtins=(compat/'cuda_device_builtins.h').read_text()
    original='static inline float rsqrtf(float a)'
    assert original in builtins
    (target/'cuda_device_builtins.h').write_text(builtins.replace(original,'static inline float strata_test_rsqrtf(float a)'))
    (target/'nemotron_ref').mkdir()
    for name in ('layout.hpp','weights.hpp','quant_moe.hpp','stream_moe.hpp','ranges.hpp','failure_latch.hpp'):
        shutil.copyfile(root/'poly-nemotron'/name,target/'nemotron_ref'/name)
    includes=[target,engine/'sycl/include/poly_compat',engine/'include',engine/'sycl/include',
              engine/'metal/include',engine/'src/poly']
    cmd=['c++','-std=c++17','-Wall','-Wextra','-Werror','-DSTRATA_HIP_GFX906',
         '-D__builtin_bitreverse32(x)=(x)']
    for inc in includes: cmd+=['-I'+str(inc)]
    proc=subprocess.run(cmd+['-fsyntax-only',str(target/'nemotron.cpp')],capture_output=True,text=True)
    if proc.returncode:
        # GitHub annotations make diagnostics visible even where the raw Actions
        # log storage host cannot be reached. Never interpolate local model data.
        print(proc.stdout, end=''); print(proc.stderr, file=sys.stderr, end='')
        for line in proc.stderr.splitlines():
            message=line.replace('%','%25').replace('\r','%0D').replace('\n','%0A')
            print('::error title=Nemotron draft compiler::'+message)
        raise SystemExit(proc.returncode)

print('Nemotron opt-in engine draft: host syntax and registration checks OK; no HIP execution')
