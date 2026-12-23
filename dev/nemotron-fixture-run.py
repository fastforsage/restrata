#!/usr/bin/env python3
"""Build a temporary sparse *synthetic* GGUF and run the fixed HIP fixture test.

Logical size is about 18 GiB, but only a few pages are written. No real model
is opened. The caller is responsible for a timeout and killing the process group.
"""
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def make_fixture(path, reader_dir):
    sys.path.insert(0, str(reader_dir))
    from gguf_reader import GGUFFile
    spec = importlib.util.spec_from_file_location('fixture_cli', ROOT/'dev/test-nemotron-layout-cli.py')
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    start, _ = fixture.write_fixture(path)
    # Refuse filesystems that allocated the whole logical file, before running
    # a potentially long test. TemporaryDirectory removes it on return/error.
    st = path.stat()
    if st.st_blocks * 512 > 64 * 1024 * 1024:
        raise RuntimeError('temporary filesystem did not create a sparse file')
    ts = {t.name: t for t in GGUFFile(path).tensors}
    with path.open('r+b') as f:
        for layer in (1, 3):
            f.seek(start + ts[f'blk.{layer}.exp_probs_b.bias'].offset)
            f.write(struct.pack('<128f', *(i/100 for i in range(128))))
        t = ts['blk.1.ffn_up_exps.weight']; stride = t.shape[0]//32*18
        f.seek(start+t.offset+127*t.shape[1]*stride)
        f.write((b'\x00\x28'+b'\x99'*16)*(t.shape[0]//32))
        t = ts['blk.1.ffn_down_exps.weight']; stride = t.shape[0]//32*18
        f.seek(start+t.offset+127*t.shape[1]*stride)
        f.write(b'\x00\x28'+b'\x99'*16)
        t = ts['blk.1.ffn_up_shexp.weight']; f.seek(start+t.offset)
        f.write((b'\x00\x28'+b'\x01'*32)*(t.shape[0]//32))
        t = ts['blk.1.ffn_down_shexp.weight']; f.seek(start+t.offset)
        f.write(b'\x00\x28'+b'\x01'*32)
    return path


def run_fixture(reader_dir, binary):
    with tempfile.TemporaryDirectory(prefix='restrata-nemotron-synthetic-') as tmp:
        path = make_fixture(Path(tmp)/'synthetic.gguf', reader_dir)
        st = path.stat()
        print(f'[INFO] temporary synthetic GGUF: logical={st.st_size} allocated={st.st_blocks*512} bytes; no real model', flush=True)
        subprocess.run([str(binary), '--fixture', str(path)], check=True)
    print('[PASS] temporary synthetic GGUF removed', flush=True)


if __name__ == '__main__':
    if len(sys.argv) != 1:
        raise SystemExit('This test accepts no arguments')
    run_fixture('/workspace/terminal/tools', '/usr/local/bin/restrata-nemotron-moe-hip-test')
