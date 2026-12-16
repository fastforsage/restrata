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


def quantize_q8_k(x):
    """Emulate ggml Q8_K activations: signed max, one F32 scale per 256."""
    blocks = np.asarray(x, dtype=np.float32).reshape(-1, 256)
    max_idx = np.abs(blocks).argmax(axis=1)
    signed_max = blocks[np.arange(blocks.shape[0]), max_idx]
    scale_inv = np.divide(np.float32(-127), signed_max, out=np.zeros_like(signed_max), where=signed_max != 0)
    scale = np.divide(np.float32(1), scale_inv, out=np.zeros_like(scale_inv), where=scale_inv != 0)
    q = np.clip(np.rint(blocks * scale_inv[:, None]), -127, 127)
    return (q * scale[:, None]).astype(np.float32).reshape(-1)


def quantize_q8_1(x):
    """Emulate finite Q8_1 activation codes and F16 scale per 32."""
    blocks = np.asarray(x, dtype=np.float32).reshape(-1, 32)
    d = np.min(np.stack((np.abs(blocks).max(axis=1) / np.float32(127),
                         np.full(blocks.shape[0], np.float32(65504)))), axis=0)
    q = np.divide(blocks, d[:, None], out=np.zeros_like(blocks), where=d[:, None] != 0)
    q = np.clip(np.copysign(np.floor(np.abs(q) + .5), q), -127, 127)
    stored_d = d.astype(np.float16).astype(np.float32)
    return (q * stored_d[:, None]).astype(np.float32).reshape(-1)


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
    # CPU ggml uses Q8_K blocks of 256, GPU native MMVQ uses Q8_1 blocks of
    # 32 with F16 scales. These emulate activation quantization, not summation
    # order of either backend. Large errors against F32 can be expected.
    vectors = np.column_stack((inputs, quantize_q8_k(inputs[:, 0]),
                               quantize_q8_1(inputs[:, 1]),
                               quantize_q8_1(inputs[:, 0]),
                               quantize_q8_k(inputs[:, 1])))
    result = products(t.data, vectors, lambda x: dequantize(x, t.tensor_type))
    report('CPU output vs F32 product on CPU input', cpu_out, result[:, 0])
    report('GPU output vs F32 product on GPU input', gpu_out, result[:, 1])
    report('CPU output vs emulated Q8_K product', cpu_out, result[:, 2])
    report('GPU output vs emulated Q8_1 product', gpu_out, result[:, 3])
    report('Q8_1 vs Q8_K on identical CPU input', result[:, 4], result[:, 2])
    report('Q8_1 vs Q8_K on identical GPU input', result[:, 3], result[:, 5])
    report('Effect of differing Mamba inputs (F32 products)', result[:, 1], result[:, 0])
    report('GPU output vs CPU output', gpu_out, cpu_out)
    print('Diagnostic only: emulations do not reproduce backend summation order or prove model correctness.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, ImportError) as e:
        sys.exit(f'projection analysis failed: {e}')
