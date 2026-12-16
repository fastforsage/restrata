#!/usr/bin/env python3
"""Recalculate layer 0 SSM output projection from saved CPU/GPU traces.

Read-only, CPU-only diagnostic; quantized weights are dequantized to F32.
No GPU or service restart required. Does not assert model correctness.
"""
import argparse
import sys
import numpy as np


def find_vector(path, pos, stage, length):
    prefix = f'GRANITE_TRACE {pos} 0 {stage} '
    with open(path, encoding='utf-8', errors='strict') as f:
        for line in f:
            if line.startswith(prefix):
                v = np.fromstring(line[len(prefix):], sep=' ', dtype=np.float32)
                if v.size != length or not np.isfinite(v).all():
                    raise ValueError(f'invalid {stage} at position {pos}: {v.size} values')
                return v
    raise ValueError(f'missing {stage} position {pos} in {path}')


def products(data, vectors, dequantize, chunk=32):
    """Weight rows x input columns, processing a few rows at a time."""
    if len(data.shape) != 2 or vectors.ndim != 2:
        raise ValueError('expected matrix weights and column vectors')
    out = np.empty((data.shape[0], vectors.shape[1]), dtype=np.float32)
    for first in range(0, data.shape[0], chunk):
        w = np.asarray(dequantize(data[first:first + chunk]), dtype=np.float32)
        if w.shape != (min(chunk, data.shape[0] - first), vectors.shape[0]):
            raise ValueError(f'unexpected dequantized shape {w.shape}')
        out[first:first + chunk] = w @ vectors
    return out


def report(name, actual, expected):
    diff = actual.astype(np.float64) - expected.astype(np.float64)
    norm = np.linalg.norm(expected.astype(np.float64))
    print(f'{name}: rel_l2={np.linalg.norm(diff)/max(norm,1e-30):.7g} '
          f'max_abs={np.max(np.abs(diff)):.7g}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model')
    parser.add_argument('cpu_log')
    parser.add_argument('gpu_log')
    parser.add_argument('--position', type=int, default=0, choices=(0, 1, 2))
    args = parser.parse_args()
    # The pinned reader and dequantizer are provided by the existing test image.
    import gguf
    from gguf.quants import dequantize
    inputs = np.column_stack((find_vector(args.cpu_log, args.position, 'mamba_norm', 8192),
                              find_vector(args.gpu_log, args.position, 'mamba_norm', 8192)))
    cpu_out = find_vector(args.cpu_log, args.position, 'mamba_out', 4096)
    gpu_out = find_vector(args.gpu_log, args.position, 'mamba_out', 4096)
    reader = gguf.GGUFReader(args.model, mode='r')
    found = [t for t in reader.tensors if t.name == 'blk.0.ssm_out.weight']
    if len(found) != 1:
        raise ValueError('expected exactly one blk.0.ssm_out.weight tensor')
    t = found[0]
    if list(t.shape) != [8192, 4096] or t.tensor_type != gguf.GGMLQuantizationType.Q4_K:
        raise ValueError(f'unexpected tensor shape/type: {t.shape}, {t.tensor_type}')
    print(f'Position {args.position}, {t.name}, {t.tensor_type.name}: dequantize to F32 and multiply on CPU')
    exact = products(t.data, inputs, lambda x: dequantize(x, t.tensor_type))
    report('CPU output vs F32 reference on CPU input', cpu_out, exact[:, 0])
    report('GPU output vs F32 reference on GPU input', gpu_out, exact[:, 1])
    report('Effect of differing Mamba inputs (F32 products)', exact[:, 1], exact[:, 0])
    report('GPU output vs CPU output', gpu_out, cpu_out)
    print('Diagnostic only: quantized activation arithmetic may differ from F32; this does not by itself locate a bug.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, ImportError) as e:
        sys.exit(f'projection analysis failed: {e}')
