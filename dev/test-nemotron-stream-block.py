#!/usr/bin/env python3
"""Sparse full-shape fixture exercises each block family and state management."""
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
root=Path(__file__).resolve().parents[1]
if len(sys.argv)!=3:
    raise SystemExit('usage: test-nemotron-stream-block.py <binary> <PolyStrata checkout>')
binary=str(Path(sys.argv[1]).resolve())
sys.path.insert(0,str(Path(sys.argv[2])/'terminal/tools'))
from gguf_reader import GGUFFile
spec=importlib.util.spec_from_file_location('fixture_cli',root/'dev/test-nemotron-layout-cli.py')
fixture=importlib.util.module_from_spec(spec); spec.loader.exec_module(fixture)
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/'synthetic.gguf'; start,_=fixture.write_fixture(path)
    ts={t.name:t for t in GGUFFile(path).tensors}
    with path.open('r+b') as f:
        def write(name,offset,data):
            f.seek(start+ts[name].offset+offset); f.write(data)
        for layer in (0,1,5):
            write(f'blk.{layer}.attn_norm.weight',0,struct.pack('<2688f',*[1]*2688))
        # MoE selection is unambiguous, but all expert weights are zero.
        write('blk.1.exp_probs_b.bias',0,struct.pack('<128f',*range(128)))
        # Attention returns normalized[0]. Mamba and MoE return zero.
        coeff=b'\x00\x3c\x01'+b'\x00'*31
        write('blk.5.attn_v.weight',0,coeff)
        write('blk.5.attn_output.weight',0,coeff)
    subprocess.run([binary,str(path)],check=True)
print('Streamed synthetic blocks: no real GGUF, GPU, or engine integration tested')
