#!/usr/bin/env python3
"""Compare opt-in per-layer diagnostic snapshots. Not a correctness verdict."""
import math
import sys

STAGES = ('attn_norm', 'mamba_proj', 'mamba_conv', 'mamba2_y_add_d', 'mamba_norm',
          'mamba_out', 'attn_out', 'ffn_inp', 'ffn_norm', 'l_out')


def read(path):
    out = {}
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            if not line.startswith('GRANITE_TRACE '):
                continue
            parts = line.split()
            if len(parts) < 5:
                raise ValueError(f'malformed trace in {path}')
            pos, layer = int(parts[1]), int(parts[2])
            stage = parts[3]
            if stage not in STAGES:
                raise ValueError(f'unknown stage {stage}')
            key = (pos, layer, stage)
            if key in out:
                raise ValueError(f'duplicate trace {key} in {path}')
            values = [float(x) for x in parts[4:]]
            if not values or not all(math.isfinite(x) for x in values):
                raise ValueError(f'empty/nonfinite trace {key} in {path}')
            out[key] = values
    return out


def main(cpu_path, gpu_path):
    cpu, gpu = read(cpu_path), read(gpu_path)
    common = cpu.keys() & gpu.keys()
    if not common:
        raise ValueError('no matching trace snapshots; see full logs')
    missing = sorted(cpu.keys() ^ gpu.keys())
    print(f'Trace snapshots: CPU={len(cpu)} GPU={len(gpu)} matched={len(common)} missing={len(missing)}')
    if missing:
        print('Missing (first 8):', missing[:8])
    metrics = []
    for key in common:
        a, b = cpu[key], gpu[key]
        if len(a) != len(b):
            raise ValueError(f'shape mismatch for {key}: {len(a)} vs {len(b)}')
        norm = math.sqrt(sum(x*x for x in a))
        err = math.sqrt(sum((x-y)**2 for x,y in zip(a,b)))
        metrics.append((key, err / max(norm, 1e-30), max(abs(x-y) for x,y in zip(a,b))))
    metrics.sort(key=lambda m: (m[0][0], m[0][1], STAGES.index(m[0][2])))
    for pos in sorted({m[0][0] for m in metrics}):
        rows = [m for m in metrics if m[0][0] == pos]
        print(f'Position {pos}: first 16 snapshots (relative L2, max absolute error):')
        for (p, layer, stage), rel, maximum in rows[:16]:
            print(f'  layer={layer:02d} {stage:10s} rel_l2={rel:.6g} max_abs={maximum:.6g}')
        key, rel, maximum = max(rows, key=lambda m: m[1])
        print(f'  worst: layer={key[1]:02d} {key[2]} rel_l2={rel:.6g} max_abs={maximum:.6g}')
    # ffn_inp = embedding + residual_scale*mamba_out on layer zero. The
    # inferred inputs reveal a scale/residual mismatch despite RMS norm hiding it.
    for pos in sorted({k[0] for k in common}):
        kf, km = (pos, 0, 'ffn_inp'), (pos, 0, 'mamba_out')
        if kf in common and km in common and len(cpu[kf]) == len(cpu[km]) == len(gpu[kf]) == len(gpu[km]):
            a = [f - .22*m for f, m in zip(cpu[kf], cpu[km])]
            b = [f - .22*m for f, m in zip(gpu[kf], gpu[km])]
            den = math.sqrt(sum(x*x for x in a))
            rel = math.sqrt(sum((x-y)**2 for x, y in zip(a,b))) / max(den, 1e-30)
            ratio = sum(x*y for x, y in zip(a,b)) / max(sum(x*x for x in a), 1e-30)
            print(f'Position {pos}: inferred input layer 0 rel_l2={rel:.6g} gpu/cpu fit={ratio:.6g}')
    print('Diagnostic only: a tolerance and model-level acceptance tests are still required.')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit('usage: compare-granite-trace.py CPU.log GPU.log')
    try:
        main(sys.argv[1], sys.argv[2])
    except (OSError, ValueError) as e:
        sys.exit(f'trace comparison failed: {e}')
