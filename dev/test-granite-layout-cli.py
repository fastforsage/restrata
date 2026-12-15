#!/usr/bin/env python3
"""Exercise the real pinned GGUF reader and the inspection CLI on a synthetic header."""
import importlib.util
import json
import pathlib
import struct
import subprocess
import sys
import tempfile

root = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('fixture', root/'dev/test-granite-layout.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
meta, tensors = fixture.fixture()

def text(s):
    v = s.encode('utf-8')
    return struct.pack('<Q', len(v)) + v

def val(v):
    if isinstance(v, str): return struct.pack('<I',8) + text(v)
    if isinstance(v, list): return struct.pack('<IIQ',9,4,len(v)) + b''.join(struct.pack('<I',x) for x in v)
    if isinstance(v, int): return struct.pack('<II',4,v)
    if isinstance(v, float): return struct.pack('<If',6,v)
    raise TypeError(type(v))

raw = bytearray(b'GGUF'+struct.pack('<IQQ',3,len(tensors),len(meta)))
for k,v in meta.items(): raw += text(k)+val(v)
for t in tensors:
    raw += text(t.name)+struct.pack('<I',len(t.shape))+b''.join(struct.pack('<Q',x) for x in t.shape)
    raw += struct.pack('<IQ',12 if t.type_name=='Q4_K' else 0,0)
raw += b'\x00' * (-len(raw)%32)
with tempfile.TemporaryDirectory() as td:
    path=pathlib.Path(td)/'fixture.gguf'; path.write_bytes(raw)
    p=subprocess.run([sys.executable,str(root/'engine-reference/granite_layout.py'),str(path),
                      '--reader-dir',str(pathlib.Path(sys.argv[1])/'terminal/tools')],
                     check=True, capture_output=True,text=True)
    report=json.loads(p.stdout)
    assert report['kv_heads_by_layer']==[0,1] and report['mamba_blocks']==1 and report['attention_blocks']==1
    assert 'NOT validated' in report['warning']
    path.write_bytes(b'bad!')
    p=subprocess.run([sys.executable,str(root/'engine-reference/granite_layout.py'),str(path),
                      '--reader-dir',str(pathlib.Path(sys.argv[1])/'terminal/tools')],capture_output=True,text=True)
    assert p.returncode != 0 and 'Granite layout:' in p.stderr
print('Granite GGUF header CLI tests passed')
