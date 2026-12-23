#!/usr/bin/env python3
"""Full-sized sparse attention weights; no real model or GPU."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
root=Path(__file__).resolve().parents[1]
if len(sys.argv)!=3:
    raise SystemExit('usage: test-nemotron-stream-attention.py <binary> <PolyStrata checkout>')
binary=str(Path(sys.argv[1]).resolve())
sys.path.insert(0,str(Path(sys.argv[2])/'terminal/tools'))
from gguf_reader import GGUFFile
spec=importlib.util.spec_from_file_location('fixture_cli',root/'dev/test-nemotron-layout-cli.py')
fixture=importlib.util.module_from_spec(spec); spec.loader.exec_module(fixture)
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/'synthetic.gguf'
    start,_=fixture.write_fixture(path)
    ts={t.name:t for t in GGUFFile(path).tensors}
    with path.open('r+b') as f:
        # Zero Q/K produces equal causal weights. V and output select dimension 0.
        for name in ['blk.5.attn_v.weight','blk.5.attn_output.weight']:
            f.seek(start+ts[name].offset); f.write(b'\x00\x3c\x01'+b'\x00'*31)
    subprocess.run([binary,str(path)],check=True)
print('Streamed synthetic attention: no real GGUF, GPU, or engine integration tested')
