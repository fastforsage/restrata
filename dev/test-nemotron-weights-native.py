#!/usr/bin/env python3
"""Exercise native GGUF weight views against a synthetic sparse GGUF."""
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
if len(sys.argv) != 3:
    raise SystemExit('usage: test-nemotron-weights-native.py <native binary> <PolyStrata checkout>')
binary = str(Path(sys.argv[1]).resolve())
sys.path.insert(0, str(Path(sys.argv[2])/'terminal/tools'))
from gguf_reader import GGUFFile
spec = importlib.util.spec_from_file_location('fixture_cli', root/'dev/test-nemotron-layout-cli.py')
fixture = importlib.util.module_from_spec(spec); spec.loader.exec_module(fixture)

with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)/'synthetic.gguf'
    data_start, _ = fixture.write_fixture(path)
    ts = {t.name:t for t in GGUFFile(path).tensors}
    q4=ts['blk.1.ffn_up_exps.weight']; q8=ts['blk.5.attn_k.weight']; norm=ts['blk.0.ssm_a']
    s4=q4.shape[0]//32*18; s8=q8.shape[0]//32*34
    with path.open('r+b') as f:
        for expert, quant in [(7,b'\x99'),(8,b'\x77')]:
            f.seek(data_start+q4.offset+(expert*q4.shape[1]+3)*s4)
            f.write((b'\x00\x3c' + quant*16)*(q4.shape[0]//32))
        f.seek(data_start+q8.offset+2*s8)
        f.write((b'\x00\x3c' + b'\x01'*32)*(q8.shape[0]//32))
        f.seek(data_start+norm.offset); f.write(struct.pack('<64f',*range(64)))
    subprocess.run([binary,str(path)],check=True)
print('Native weight views tested on synthetic fixture; no real model or GPU tested')
