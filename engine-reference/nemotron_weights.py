#!/usr/bin/env python3
"""Bounded, read-only GGUF tensor reader for Nemotron diagnostics, not inference.

The complete observed header and tensor extents must pass nemotron_layout before
any payload is read. Individual quantized rows are returned as raw GGML blocks;
values are not claimed to be verified and this code is not connected to the GPU.
"""
from dataclasses import dataclass
import os
import pathlib
import struct

from nemotron_layout import ATTENTION, MAMBA, MOE, LayoutError, inspect, inspect_storage

MAX_READ = 1024 * 1024
_QUANTS = {'Q4_0': (32, 18), 'Q8_0': (32, 34), 'F32': (1, 4)}


def _identity(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


@dataclass(frozen=True)
class TensorDescriptor:
    name: str
    shape: tuple[int, ...]
    type_name: str
    offset: int


class Weights:
    """One already-downloaded, unsplit Q4_0 GGUF; reads from the opened inode.

    The reader class must be the pinned PolyStrata GGUFFile, supplied by the
    caller. Metadata and the opened file are checked for replacement/modification;
    timestamp detection can miss writes on coarse/frozen clocks. This is not
    a cryptographic integrity or concurrent-writer guarantee.
    """
    def __init__(self, path, reader_class):
        self.path = pathlib.Path(path)
        self._file = self.path.open('rb')
        try:
            before = _identity(os.fstat(self._file.fileno()))
            self.gguf = reader_class(self.path)
            after = _identity(os.fstat(self._file.fileno()))
            named = _identity(self.path.stat())
            if before != after or after != named:
                raise LayoutError('GGUF changed or was replaced during header reading')
            self.layout = inspect(self.gguf.metadata, self.gguf.tensors)
            self.storage = inspect_storage(after[2], self.gguf.data_start, self.gguf.alignment, self.gguf.tensors)
            self._expected = after
            self._data_start = self.gguf.data_start
            self._tensors = {t.name: TensorDescriptor(t.name, tuple(t.shape), t.type_name, t.offset)
                             for t in self.gguf.tensors}
        except BaseException:
            self._file.close()
            raise

    def close(self):
        self._file.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _checked_read(self, offset, count):
        if type(offset) is not int or type(count) is not int or offset < 0 or count <= 0 or count > MAX_READ:
            raise LayoutError('invalid or excessive read request')
        if _identity(os.fstat(self._file.fileno())) != self._expected:
            raise LayoutError('GGUF changed since validation')
        if offset < self._data_start or offset + count > self._expected[2]:
            raise LayoutError('read outside validated GGUF data')
        chunks = []
        done = 0
        while done < count:
            part = os.pread(self._file.fileno(), count - done, offset + done)
            if not part:
                raise LayoutError('short tensor read')
            chunks.append(part)
            done += len(part)
        if _identity(os.fstat(self._file.fileno())) != self._expected:
            raise LayoutError('GGUF changed while reading')
        return b''.join(chunks)

    def tensor(self, name):
        try:
            return self._tensors[name]
        except (KeyError, TypeError):
            raise LayoutError(f'unknown tensor {name!r}') from None

    def layer(self, index):
        """Describe one validated trunk block without reading tensor payloads.

        Tensor objects are immutable descriptor snapshots, not loaded weights.
        A caller must not combine this dispatch table with a different file.
        """
        if type(index) is not int or not 0 <= index < 52:
            raise LayoutError('layer index out of bounds')
        if index in MAMBA:
            kind = 'mamba'
            names = ('ssm_a', 'ssm_d', 'ssm_conv1d.bias', 'ssm_conv1d.weight',
                     'ssm_dt.bias', 'ssm_in.weight', 'ssm_norm.weight', 'ssm_out.weight')
        elif index in ATTENTION:
            kind = 'attention'
            names = ('attn_q.weight', 'attn_k.weight', 'attn_v.weight', 'attn_output.weight')
        elif index in MOE:
            kind = 'moe'
            names = ('exp_probs_b.bias', 'ffn_gate_inp.weight', 'ffn_up_exps.weight',
                     'ffn_down_exps.weight', 'ffn_up_shexp.weight', 'ffn_down_shexp.weight')
        else:
            raise LayoutError('unsupported trunk block')
        prefix = f'blk.{index}.'
        return {'index': index, 'kind': kind,
                'tensors': {name: self.tensor(prefix + name) for name in ('attn_norm.weight', *names)}}

    def row(self, name, row, expert=None):
        """Return raw row bytes, using GGUF [columns, rows, experts] layout."""
        t = self.tensor(name)
        if len(t.shape) not in (2, 3):
            raise LayoutError(f'{name}: expected a 2D matrix or 3D expert matrix')
        if type(row) is not int or not 0 <= row < t.shape[1]:
            raise LayoutError(f'{name}: row out of bounds')
        if len(t.shape) == 3:
            if type(expert) is not int or not 0 <= expert < t.shape[2]:
                raise LayoutError(f'{name}: expert index required and must be in range')
            linear_row = expert * t.shape[1] + row
        else:
            if expert is not None:
                raise LayoutError(f'{name}: expert index is not valid for a 2D matrix')
            linear_row = row
        block, size = _QUANTS[t.type_name]
        row_bytes = (t.shape[0] // block) * size
        return self._checked_read(self._data_start + t.offset + linear_row * row_bytes, row_bytes)

    def f32(self, name):
        """Read a bounded, small F32 tensor in GGUF storage order."""
        t = self.tensor(name)
        if t.type_name != 'F32':
            raise LayoutError(f'{name}: expected F32 tensor')
        n = 1
        for d in t.shape:
            n *= d
        data = self._checked_read(self._data_start + t.offset, n * 4)
        return list(struct.unpack('<' + 'f' * n, data))
