#!/usr/bin/env python3
import pathlib
import subprocess
import tempfile
root = pathlib.Path(__file__).resolve().parent.parent
compare = root / 'scripts/compare-granite-trace.py'
with tempfile.TemporaryDirectory() as d:
    cpu, gpu = pathlib.Path(d) / 'cpu', pathlib.Path(d) / 'gpu'
    cpu.write_text('GRANITE_TRACE 0 0 attn_norm 3 4\nGRANITE_TRACE 0 0 l_out 1 0\n')
    gpu.write_text('GRANITE_TRACE 0 0 attn_norm 0 0\nGRANITE_TRACE 0 0 l_out 1 1\n')
    p = subprocess.run(['python3', str(compare), str(cpu), str(gpu)], capture_output=True, text=True)
    assert p.returncode == 0 and 'rel_l2=1' in p.stdout and 'matched=2' in p.stdout, p.stdout + p.stderr
    cpu.write_text('GRANITE_TRACE 0 0 ffn_inp 1 2\nGRANITE_TRACE 0 0 mamba_out 0 0\n')
    gpu.write_text('GRANITE_TRACE 0 0 ffn_inp 2 4\nGRANITE_TRACE 0 0 mamba_out 0 0\n')
    p = subprocess.run(['python3', str(compare), str(cpu), str(gpu)], capture_output=True, text=True)
    assert p.returncode == 0 and 'gpu/cpu fit=2' in p.stdout, p.stdout + p.stderr
    gpu.write_text('GRANITE_TRACE 0 0 attn_norm nan 0\n')
    p = subprocess.run(['python3', str(compare), str(cpu), str(gpu)], capture_output=True, text=True)
    assert p.returncode != 0 and 'nonfinite' in p.stderr, p.stderr
    gpu.write_text('no traces\n')
    p = subprocess.run(['python3', str(compare), str(cpu), str(gpu)], capture_output=True, text=True)
    assert p.returncode != 0 and 'no matching' in p.stderr, p.stderr
print('Granite trace comparator tests passed')
