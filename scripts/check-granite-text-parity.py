#!/usr/bin/env python3
"""CPU/GPU next-token top-10 for two identical real chat prompts."""
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('tools', here / 'check-granite-overnight.py')
tools = importlib.util.module_from_spec(spec); spec.loader.exec_module(tools)
spec = importlib.util.spec_from_file_location('cmp', here / 'compare-granite-long.py')
cmp = importlib.util.module_from_spec(spec); spec.loader.exec_module(cmp)
PROMPTS = [('en', 'What is 17 times 23?'), ('ru', 'Объясни кратко, почему небо голубое.')]


def run(service, gpu, cpu, model, name, folder):
    folder = Path(folder)
    for label, text in PROMPTS:
        ids = tools.text_tool(service, cpu, model, 'prompt', text)
        if not re.fullmatch(r'\d+(?:,\d+)*', ids) or len(ids.split(',')) > 120:
            raise ValueError(f'invalid prompt tokens: {label}')
        print(f'TEXT PARITY {label}: {len(ids.split(","))} tokens, CPU processing...', flush=True)
        command_cpu = ['docker', 'run', '--name', name, '--rm', '--volumes-from', service + ':ro',
                       cpu, model, '--prompt-ids', ids]
        with (folder / f'text-parity-{label}-cpu.log').open('w', encoding='utf-8') as out:
            subprocess.run(command_cpu, stdout=out, stderr=subprocess.STDOUT, check=True, timeout=10800)
        cpu_lines = (folder / f'text-parity-{label}-cpu.log').read_text(encoding='utf-8', errors='replace').splitlines()
        cpu_top = [line.split(' top ', 1)[1] for line in cpu_lines if re.match(r'^after \d+ top ', line)]
        command_gpu = ['docker', 'run', '--name', name, '--rm', '--device=/dev/kfd', '--device=/dev/dri',
                       '--volumes-from', service + ':ro', '-e', 'RESTRATA_EXPERIMENTAL_GRANITE=1',
                       '--entrypoint', '/usr/local/bin/strata-poly', gpu, '--model', model, '--tokens', ids,
                       '--top-probs', '10', '--max-new', '1', '--max-context', '128', '--window', '1', '--no-draft']
        with (folder / f'text-parity-{label}-gpu.log').open('w', encoding='utf-8') as out:
            subprocess.run(command_gpu, stdout=out, stderr=subprocess.STDOUT, check=True, timeout=7200)
        gpu_lines = (folder / f'text-parity-{label}-gpu.log').read_text(encoding='utf-8', errors='replace').splitlines()
        gpu_top = [line[4:] for line in gpu_lines if line.startswith('top ')]
        if len(cpu_top) != 1 or len(gpu_top) != 1: raise ValueError(f'{label}: missing or extra distributions')
        a, b = cmp.distribution(cpu_top[0]), cmp.distribution(gpu_top[0])
        overlap = len({t for t, _ in a} & {t for t, _ in b})
        print(f'TEXT PARITY RESULT {label}: cpu={a[0][0]}:{a[0][1]:.6g} '
              f'gpu={b[0][0]}:{b[0][1]:.6g} overlap={overlap}/10 (review; no approved tolerance)', flush=True)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 7: raise ValueError('usage: text-parity SERVICE GPU CPU MODEL NAME LOGDIR')
        run(*sys.argv[1:])
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:
        sys.exit(f'text parity failed: {e}')
