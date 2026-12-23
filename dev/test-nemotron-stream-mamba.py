#!/usr/bin/env python3
"""Full-sized sparse Mamba weights; no real model or GPU."""
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
root=Path(__file__).resolve().parents[1]
if len(sys.argv)!=3:
    raise SystemExit('usage: test-nemotron-stream-mamba.py <binary> <PolyStrata checkout>')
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
            f.seek(start+ts['blk.0.'+name].offset+offset); f.write(data)
        coeff=b'\x00\x3c\x01'+b'\x00'*31
        # z[0] and x[0] select input[0]. Output selects gated y[0].
        write('ssm_in.weight',0,coeff)
        write('ssm_in.weight',4096*(2688//32*34),coeff)
        # B[0] and C[0] also receive the input and drive the scan.
        for row in (8192,9216):
            write('ssm_in.weight',row*(2688//32*34),coeff)
        write('ssm_out.weight',0,coeff)
        write('ssm_conv1d.weight',0,struct.pack('<4f',0,0,1,1))
        for channel in (4096,5120):
            write('ssm_conv1d.weight',channel*16,struct.pack('<4f',0,0,0,1))
        write('ssm_d',0,struct.pack('<f',1))
        write('ssm_norm.weight',0,struct.pack('<4096f',*[1]*4096))
    subprocess.run([binary,str(path)],check=True)
print('Streamed synthetic Mamba: no real GGUF, GPU, or engine integration tested')
