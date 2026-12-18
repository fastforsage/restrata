#!/usr/bin/env python3
"""Compare real-GGUF Python tokenizer IDs against pinned llama.cpp; no GPU/service stop."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(service, gpu, cpu, model):
    py = ['docker', 'run', '--rm', '--volumes-from', service + ':ro',
          '-v', str(ROOT / 'scripts/granite-tokenizer-vectors.py') + ':/vectors.py:ro',
          '--entrypoint', '/workspace/.venv/bin/python', gpu, '/vectors.py', model]
    p = subprocess.run(py, capture_output=True, text=True, timeout=600, check=True)
    for line in p.stdout.splitlines():
        if not line.startswith('TOKENIZER_VECTORS '): print(line, flush=True)
    lines = [x[len('TOKENIZER_VECTORS '):] for x in p.stdout.splitlines() if x.startswith('TOKENIZER_VECTORS ')]
    if len(lines) != 1: raise ValueError('tokenizer vectors missing or duplicated')
    rows = json.loads(lines[0])
    if not isinstance(rows, list) or len(rows) < 20: raise ValueError('insufficient tokenizer vectors')
    bad = 0
    for i, row in enumerate(rows):
        command = ['docker', 'run', '--rm', '--volumes-from', service + ':ro',
                   '--entrypoint', '/usr/local/bin/granite-text', cpu, model,
                   'encode-special' if row['special'] else 'encode', row['text']]
        ref = subprocess.run(command, capture_output=True, text=True, timeout=300, check=True).stdout.strip()
        if ref and not re.fullmatch(r'\d+(?:,\d+)*', ref): raise ValueError('malformed oracle token IDs')
        expected = list(map(int, ref.split(','))) if ref else []
        actual = row['ids']
        if actual != expected:
            bad += 1
            print(f'MISMATCH case={i} special={row["special"]} text={row["text"]!r}\n  python={actual}\n  llama={expected}', flush=True)
        else:
            print(f'PASS case={i} special={row["special"]} tokens={len(actual)}', flush=True)
    print(f'TOKENIZER RESULT: {len(rows)-bad}/{len(rows)} exact; mismatches={bad}', flush=True)
    if bad: raise ValueError('tokenizer parity failed; API probe must not proceed')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 5: raise ValueError('usage: check-granite-tokenizer.py SERVICE GPU_IMAGE CPU_IMAGE MODEL')
        run(*sys.argv[1:])
    except subprocess.CalledProcessError as e:
        sys.exit(f'tokenizer check failed: {e}; stderr: {(e.stderr or "")[-3000:]}')
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        sys.exit(f'tokenizer check failed: {e}')
