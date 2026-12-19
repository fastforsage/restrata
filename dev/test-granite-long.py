#!/usr/bin/env python3
import importlib.util
import pathlib
import contextlib
import io

root = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('granite_long', root / 'scripts/compare-granite-long.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
def dist(first):
    return ' '.join(f'{i}:0.05' for i in [first] + [i for i in range(20) if i != first][:9])
cpu = ['after 1 top ' + dist(5), 'after 2 top ' + dist(7),
       'after 7 top ' + dist(8), 'greedy 7 8']
gpu = ['top ' + dist(7), 'top ' + dist(9), '7,8']
with contextlib.redirect_stdout(io.StringIO()) as out:
    m.compare(cpu, gpu)
assert 'top-1 matches: 1/2' in out.getvalue()
for broken_cpu, broken_gpu in [(cpu, gpu[:-1]), (cpu, gpu[:1]), (cpu[:-1], gpu),
                               (cpu[:-1] + ['greedy 7 9'], gpu)]:
    try:
        m.compare(broken_cpu, broken_gpu)
    except ValueError:
        continue
    raise AssertionError('invalid sequence accepted')
print('Granite long comparison tests passed')
