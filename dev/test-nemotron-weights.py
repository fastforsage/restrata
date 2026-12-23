#!/usr/bin/env python3
"""Exercise bounded reads against the pinned reader using a synthetic sparse GGUF."""
import importlib.util
from dataclasses import FrozenInstanceError
import os
from pathlib import Path
import struct
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
if len(sys.argv) != 2:
    raise SystemExit('usage: test-nemotron-weights.py <PolyStrata checkout>')
sys.path.insert(0, str(root/'engine-reference'))
sys.path.insert(0, str(Path(sys.argv[1])/'terminal/tools'))
from gguf_reader import GGUFFile
from nemotron_layout import LayoutError
from nemotron_weights import MAX_READ, Weights

spec = importlib.util.spec_from_file_location('fixture_cli', root/'dev/test-nemotron-layout-cli.py')
fixture = importlib.util.module_from_spec(spec); spec.loader.exec_module(fixture)


def must_fail(fn):
    try:
        fn()
    except (LayoutError, OSError, ValueError):
        return
    raise AssertionError('invalid request accepted')


with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)/'synthetic.gguf'
    data_start, _ = fixture.write_fixture(path)
    gg = GGUFFile(path)
    ts = {t.name:t for t in gg.tensors}
    # Different signs/markers at expert and row offsets, plus a small F32 vector.
    q4 = ts['blk.1.ffn_up_exps.weight']
    q4_stride = q4.shape[0] // 32 * 18
    rowpos = data_start + q4.offset + (7 * q4.shape[1] + 3) * q4_stride
    rowpos2 = data_start + q4.offset + (8 * q4.shape[1] + 3) * q4_stride
    q8 = ts['blk.5.attn_k.weight']
    q8_stride = q8.shape[0] // 32 * 34
    q8pos = data_start + q8.offset + 2*q8_stride
    norm = ts['blk.0.ssm_a']
    with path.open('r+b') as f:
        f.seek(rowpos); f.write(b'A'*q4_stride)
        f.seek(rowpos2); f.write(b'B'*q4_stride)
        f.seek(q8pos); f.write(b'C'*q8_stride)
        f.seek(data_start+norm.offset); f.write(struct.pack('<64f', *range(64)))
    with Weights(path, GGUFFile) as w:
        assert w.layout['blocks'] == 52 and w.storage['checked_tensors'] == 401
        assert [w.layer(i)['kind'] for i in range(7)] == ['mamba','moe','mamba','moe','mamba','attention','moe']
        kinds = [w.layer(i)['kind'] for i in range(52)]
        assert (kinds.count('mamba'), kinds.count('moe'), kinds.count('attention')) == (23,23,6)
        assert w.layer(1)['tensors']['ffn_up_exps.weight'] is w.tensor('blk.1.ffn_up_exps.weight')
        try:
            w.tensor('blk.1.ffn_up_exps.weight').offset = 0
            raise AssertionError('mutable tensor descriptor')
        except FrozenInstanceError:
            pass
        for bad in (-1,52,True,'1'): must_fail(lambda: w.layer(bad))
        assert w.row(q4.name, 3, expert=7) == b'A'*q4_stride
        assert w.row(q4.name, 3, expert=8) == b'B'*q4_stride
        assert w.row(q8.name, 2) == b'C'*q8_stride
        assert w.row(q8.name, 0) == bytes(q8_stride)
        assert w.f32(norm.name) == list(map(float, range(64)))
        for call in (lambda: w.row(q4.name, 3), lambda: w.row(q4.name, 3, expert=128),
                     lambda: w.row(q4.name, -1, expert=0), lambda: w.row(q4.name, 1856, expert=0),
                     lambda: w.row(q4.name, True, expert=0), lambda: w.row(q8.name, 0, expert=0),
                     lambda: w.row('output_norm.weight', 0), lambda: w.row('unknown', 0),
                     lambda: w.f32(q4.name), lambda: w.f32('blk.1.ffn_gate_inp.weight'),
                     lambda: w._checked_read(0, 1), lambda: w._checked_read(data_start, MAX_READ+1)):
            must_fail(call)
        # A visible timestamp change invalidates subsequent reads. Filesystems
        # can have coarse/frozen timestamps; this is not an integrity check.
        with path.open('r+b') as f:
            f.seek(q8pos); f.write(b'D')
            f.flush(); os.fsync(f.fileno())
        old = path.stat().st_mtime_ns
        os.utime(path, ns=(old + 2_000_000_000, old + 2_000_000_000))
        must_fail(lambda: w.row(q8.name, 2))
    # Existing reader descriptors cannot be used after close.
    must_fail(lambda: w.row(q8.name, 2))
    # A truncated payload is rejected before a caller can ask for a row.
    with path.open('r+b') as f: f.truncate(path.stat().st_size - 1)
    must_fail(lambda: Weights(path, GGUFFile))
print('Nemotron synthetic GGUF bounded rows, expert indexing, mutation and truncation: OK')
