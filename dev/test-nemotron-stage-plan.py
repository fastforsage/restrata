#!/usr/bin/env python3
"""Test GGUF-to-staging bridge with sparse synthetic weights and a HIP shim."""
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
root=Path(__file__).resolve().parents[1]
if len(sys.argv)!=3: raise SystemExit('usage: test-nemotron-stage-plan.py <binary> <PolyStrata checkout>')
binary=str(Path(sys.argv[1]).resolve())
sys.path.insert(0,str(Path(sys.argv[2])/'terminal/tools'))
from gguf_reader import GGUFFile
spec=importlib.util.spec_from_file_location('fixture',root/'dev/test-nemotron-layout-cli.py')
fixture=importlib.util.module_from_spec(spec); spec.loader.exec_module(fixture)
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/'synthetic.gguf'; start,_=fixture.write_fixture(path)
    ts={t.name:t for t in GGUFFile(path).tensors}
    with path.open('r+b') as f:
        f.seek(start+ts['blk.1.exp_probs_b.bias'].offset)
        f.write(struct.pack('<128f',*(i/100 for i in range(128))))
        # Mark the selected expert's first row to catch wrong slices/order.
        t=ts['blk.1.ffn_up_exps.weight']; stride=t.shape[0]//32*18
        f.seek(start+t.offset+127*t.shape[1]*stride)
        f.write((b'\x00\x3c'+b'\x99'*16)*(t.shape[0]//32))
    subprocess.run([binary,str(path)],check=True)
