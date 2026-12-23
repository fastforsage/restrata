#!/usr/bin/env python3
"""Synthetic NVIDIA-pattern candidate checks. No claim of real-vocabulary parity.

Usage: PYTHONPATH=<regex deps> python3 dev/test-nemotron-tokenizer.py <PolyStrata checkout>
The candidate is intentionally not included in production Docker images yet.
"""
import importlib.util
import pathlib
import shutil
import subprocess
import sys
import tempfile

root = pathlib.Path(__file__).resolve().parents[1]
if len(sys.argv) != 2:
    raise SystemExit('usage: test-nemotron-tokenizer.py <PolyStrata checkout>')
source = pathlib.Path(sys.argv[1])
with tempfile.TemporaryDirectory() as d:
    tmp = pathlib.Path(d)
    for name in ('terminal/tools/strata_tokenizer.py', 'terminal/serve/frontend.py',
                 'terminal/serve/models.py', 'terminal/serve/server.py'):
        dst = tmp / name; dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dst)
    for patch in ('poly-granite-tokenizer.patch', 'poly-nemotron-tokenizer.patch'):
        subprocess.run(['git', 'apply', '--check', str(root / patch)], cwd=tmp, check=True)
        subprocess.run(['git', 'apply', str(root / patch)], cwd=tmp, check=True)
    spec = importlib.util.spec_from_file_location('nemotron_candidate', tmp/'terminal/tools/strata_tokenizer.py')
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    assert mod.pre_tokenizer_kind('pixtral') is None
    assert mod.pre_tokenizer_kind('nemotron35') == 'poly'
    assert 'nemotron35' in mod.IGNORE_MERGES and 'dbrx' not in mod.IGNORE_MERGES
    # Deliberately includes a whole word not reachable through any merges:
    # ignore_merges should take it, while DBRX must use byte tokens instead.
    tokens = list(mod.BYTE_TO_UNICODE.values()) + ['hello', '<|im_start|>', '<|im_end|>', '<think>']
    types = [1]*256 + [1,3,3,4]
    pix = mod.Tokenizer(tokens, [], types, pre='nemotron35')
    dbrx = mod.Tokenizer(tokens, [], types, pre='dbrx')
    assert pix.encode('hello') == [256] and len(dbrx.encode('hello')) == 5
    assert pix._pieces('hello 1234\n') == ['hello', ' ', '1', '2', '3', '4', '\n']
    assert pix.encode('<|im_start|>', parse_special=True) == [257]
    assert pix.encode('<|im_start|>', parse_special=False) != [257]
    assert pix.encode('<think>', parse_special=False) == [259]
    for text in ('Hello, world!', 'Привет, мир! 1234', '日本語', 'emoji 🌍', 'e\u0301\r\n\t'):
        assert pix.decode(pix.encode(text)) == text
print('Candidate NVIDIA-pattern synthetic tokenizer tests: OK; real-GGUF parity not tested')
