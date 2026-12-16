#!/usr/bin/env python3
"""Compare opt-in per-layer diagnostic snapshots. Not a correctness verdict."""
import math
import sys

STAGES = ('attn_norm', 'mamba_out', 'attn_out', 'ffn_inp', 'ffn_norm', 'l_out')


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
        print(f'Position {pos}: first 12 snapshots (relative L2, max absolute error):')
        for (p, layer, stage), rel, maximum in rows[:12]:
            print(f'  layer={layer:02d} {stage:10s} rel_l2={rel:.6g} max_abs={maximum:.6g}')
        key, rel, maximum = max(rows, key=lambda m: m[1])
        print(f'  worst: layer={key[1]:02d} {key[2]} rel_l2={rel:.6g} max_abs={maximum:.6g}')
    print('Diagnostic only: a tolerance and model-level acceptance tests are still required.')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit('usage: compare-granite-trace.py CPU.log GPU.log')
    try:
        main(sys.argv[1], sys.argv[2])
    except (OSError, ValueError) as e:
        sys.exit(f'trace comparison failed: {e}')
