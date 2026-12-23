#!/usr/bin/env python3
"""Entire 52-block synthetic sparse GGUF forward; NOT real-model parity."""
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
root=Path(__file__).resolve().parents[1]
if len(sys.argv)!=3:
    raise SystemExit('usage: test-nemotron-stream-model.py <binary> <PolyStrata checkout>')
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
        unit=struct.pack('<2688f',*[1]*2688)
        write('output_norm.weight',0,unit)
        coeff=b'\x00\x3c\x01'+b'\x00'*31
        coeff_pair=b'\x00\x3c\x01\x01'+b'\x00'*30
        write('token_embd.weight',0,coeff_pair)
        # A different token is used for a failed deep transaction.
        write('token_embd.weight',2688//32*34,b'\x00\x3c\x02\x01'+b'\x00'*30)
        stride=2688//32*34
        write('output.weight',7*stride,coeff)
        write('output.weight',8*stride,b'\x00\x3c\x00\x01'+b'\x00'*30)
        # Invalid output scale makes the failure happen AFTER every layer ran.
        write('output.weight',9*stride,b'\x00\x7c'+b'\x01'*32)
        for i in range(52):
            write(f'blk.{i}.attn_norm.weight',0,unit)
            name=f'blk.{i}.exp_probs_b.bias'
            if name in ts:
                write(name,0,struct.pack('<128f',*range(128)))
        # Mamba block 0: gate and x select dimension zero, D supplies scan output.
        write('blk.0.ssm_in.weight',0,coeff)
        write('blk.0.ssm_in.weight',4096*stride,coeff)
        write('blk.0.ssm_out.weight',0,coeff)
        write('blk.0.ssm_conv1d.weight',0,struct.pack('<4f',0,0,0,1))
        write('blk.0.ssm_d',0,struct.pack('<f',1))
        write('blk.0.ssm_norm.weight',0,struct.pack('<4096f',*[1]*4096))
        # MoE block 1: one nonzero shared up/down coefficient, routed zero.
        write('blk.1.ffn_up_shexp.weight',0,coeff)
        write('blk.1.ffn_down_shexp.weight',0,coeff)
        # Attention block 5: zero Q/K and selected V/output yield causal average.
        write('blk.5.attn_v.weight',0,coeff)
        write('blk.5.attn_output.weight',0,coeff)
    subprocess.run([binary,str(path)],check=True)
print('52-block synthetic CPU forward: no real GGUF, GPU or production serving tested')
