#!/usr/bin/env python3
"""Full dimensions, sparse synthetic GGUF, streamed CPU MoE; not a model test."""
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
root = Path(__file__).resolve().parents[1]
if len(sys.argv) != 3:
    raise SystemExit('usage: test-nemotron-stream-moe.py <native binary> <PolyStrata checkout>')
binary = str(Path(sys.argv[1]).resolve())
sys.path.insert(0, str(Path(sys.argv[2]) / 'terminal/tools'))
from gguf_reader import GGUFFile
spec = importlib.util.spec_from_file_location('fixture_cli', root / 'dev/test-nemotron-layout-cli.py')
fixture = importlib.util.module_from_spec(spec); spec.loader.exec_module(fixture)
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / 'synthetic.gguf'
    start, _ = fixture.write_fixture(path)
    ts = {t.name: t for t in GGUFFile(path).tensors}
    with path.open('r+b') as f:
        def write(name, offset, data):
            f.seek(start + ts['blk.1.' + name].offset + offset); f.write(data)
        write('exp_probs_b.bias', 0, struct.pack('<128f', *(i / 100 for i in range(128))))
        up = ts['blk.1.ffn_up_exps.weight']
        stride = up.shape[0] // 32 * 18
        write('ffn_up_exps.weight', 127 * up.shape[1] * stride,
              (b'\x00\x3c' + b'\x99' * 16) * (up.shape[0] // 32))
        down = ts['blk.1.ffn_down_exps.weight']
        stride = down.shape[0] // 32 * 18
        # One nonzero coefficient in expert 127, output row zero.
        write('ffn_down_exps.weight', 127 * down.shape[1] * stride,
              b'\x00\x3c\x89' + b'\x88' * 15)
        write('ffn_up_shexp.weight', 0, (b'\x00\x3c' + b'\x01' * 32) * (2688 // 32))
        write('ffn_down_shexp.weight', 0, b'\x00\x3c\x01' + b'\x00' * 31)
    subprocess.run([binary, str(path)], check=True)
print('Streamed synthetic MoE: no real GGUF, GPU, or engine integration tested')
