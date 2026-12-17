#!/usr/bin/env python3
import contextlib
import importlib.util
import io
from pathlib import Path

root = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('lifecycle', root / 'scripts/check-granite-lifecycle.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
def response(ids, resume=0, finish='length'):
    return [f'RESUME {resume}'] + [f'T {i}' for i in ids] + [f'DONE {len(ids)} 2 1 1 {finish} 0 0 0']
a, b = response([3, 4]), response([8], finish='stop')
with contextlib.redirect_stdout(io.StringIO()) as out:
    m.check(a + b + a)
assert 'A1 == A2' in out.getvalue()
for lines in (a + b, a + b + response([4, 3]), a + b + a + ['ERR failed'],
              a + b + ['T 3', 'DONE 1 2 1 1 length']):
    try:
        with contextlib.redirect_stdout(io.StringIO()): m.check(lines)
    except ValueError:
        continue
    raise AssertionError('invalid responses accepted')
print('Granite lifecycle comparison tests passed')
