#!/usr/bin/env python3
"""Synthetic sparse GGUF integration test; no real model or tensor payload."""
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('fixture', root/'dev/test-nemotron-layout.py')
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
metadata, tensors = mod.fixture()

def u32(v): return struct.pack('<I', v)
def u64(v): return struct.pack('<Q', v)
def string(v):
    b = v.encode('utf-8')
    return u64(len(b)) + b

def meta(value):
    if type(value) is bool: return u32(7) + struct.pack('<?', value)
    if type(value) is int: return u32(4) + u32(value)
    if type(value) is float: return u32(6) + struct.pack('<f', value)
    if type(value) is str: return u32(8) + string(value)
    if type(value) is list and all(type(x) is int for x in value):
        return u32(9) + u32(4) + u64(len(value)) + b''.join(u32(x) for x in value)
    raise TypeError(type(value))

alignment = 32
def align(n): return (n + alignment - 1) // alignment * alignment
ids = {'F32': 0, 'Q4_0': 2, 'Q8_0': 8}
blocks = {'F32': (1,4), 'Q4_0':(32,18), 'Q8_0':(32,34)}
header = bytearray(struct.pack('<IIQQ', 0x46554747, 3, len(tensors), len(metadata)))
for key, val in metadata.items(): header += string(key) + meta(val)
offset = 0
for tensor in tensors:
    offset = align(offset)
    header += string(tensor.name) + u32(len(tensor.shape))
    header += b''.join(u64(dim) for dim in tensor.shape) + u32(ids[tensor.type_name]) + u64(offset)
    n, size = blocks[tensor.type_name]
    count = tensor.shape[0] // n
    for dim in tensor.shape[1:]: count *= dim
    offset += count * size

def write_fixture(path):
    data_start = align(len(header))
    with path.open('wb') as file:
        file.write(header)
        file.truncate(data_start + offset)  # sparse: no allocated model weights
    return data_start, offset


def main():
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-nemotron-layout-cli.py <PolyStrata checkout>')
    reader_dir = Path(sys.argv[1]) / 'terminal/tools'
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / 'synthetic.gguf'
        data_start, payload_size = write_fixture(p)
        command = [sys.executable, str(root/'engine-reference/nemotron_layout.py'), str(p), '--reader-dir', str(reader_dir)]
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        report = json.loads(result.stdout)
        assert report['storage']['checked_tensors'] == 401
        assert report['storage']['data_start'] == data_start
        assert (report['mamba_blocks'], report['moe_blocks'], report['attention_blocks']) == (23, 23, 6)
        with p.open('r+b') as file: file.truncate(data_start + payload_size - 1)
        result = subprocess.run(command, capture_output=True, text=True)
        assert result.returncode == 1 and 'tensor extends beyond file' in result.stderr, result.stderr
    print('Nemotron header+extent CLI: valid synthetic sparse GGUF accepted, truncated file rejected')


if __name__ == '__main__': main()
