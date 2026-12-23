#!/usr/bin/env python3
"""Native preflight integration on a sparse reconstructed header, not real weights."""
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
if len(sys.argv) != 2:
    raise SystemExit('usage: test-nemotron-layout-native.py <native binary>')
binary = str(Path(sys.argv[1]).resolve())
spec = importlib.util.spec_from_file_location('fixture', root/'dev/test-nemotron-layout-cli.py')
fixture = importlib.util.module_from_spec(spec); spec.loader.exec_module(fixture)

def run(path, ok, detail=''):
    p = subprocess.run([binary, str(path)], capture_output=True, text=True)
    if ok:
        assert p.returncode == 0 and '401 tensors, Mamba=23 MoE=23 attention=6' in p.stdout, p.stderr
    else:
        assert p.returncode != 0 and detail in p.stderr, (p.returncode,p.stdout,p.stderr)


def desc_offset(name):
    data=fixture.header; text=name.encode()
    start=data.index(text)+len(text)
    dims=struct.unpack_from('<I',data,start)[0]
    return start+4+8*dims+4

with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)/'fixture.gguf'
    data_start, length = fixture.write_fixture(path)
    run(path,True)
    # Tensor extent stops one byte before the declared last tensor ends.
    with path.open('r+b') as f: f.truncate(data_start+length-1)
    run(path,False,'past EOF')
    fixture.write_fixture(path)
    # Change a real-shape expert tensor's first dimension, fail before loading.
    name='blk.1.ffn_up_exps.weight'.encode(); pos=fixture.header.index(name)+len(name)+4
    with path.open('r+b') as f: f.seek(pos); f.write(struct.pack('<Q', 2656))
    run(path,False,'invalid tensor')
    fixture.write_fixture(path)
    # Overlap two otherwise valid F32 tensors by copying the earlier offset.
    a=desc_offset('blk.0.ssm_a'); b=desc_offset('blk.2.ssm_a')
    with path.open('r+b') as f:
        f.seek(a); offset=f.read(8)
        f.seek(b); f.write(offset)
    run(path,False,'overlapping tensors')
    fixture.write_fixture(path)
    # Change the KV head count for layer zero (an SSM block).
    key=b'nemotron_h_moe.attention.head_count_kv'
    pos=fixture.header.index(key)+len(key)+4+4+8
    with path.open('r+b') as f: f.seek(pos); f.write(struct.pack('<I',2))
    run(path,False,'head_count_kv')
print('Native GGUF preflight: valid synthetic header passes; truncation, shape, overlap and map rejected')
