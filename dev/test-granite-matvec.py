#!/usr/bin/env python3
import importlib.util
import pathlib
import tempfile
import numpy as np
root = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('matvec', root / 'scripts/analyze-granite-matvec.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
z = np.zeros(256, dtype=np.float32)
np.testing.assert_array_equal(m.quantize_q8_k(z), z)
np.testing.assert_array_equal(m.quantize_q8_1(z), z)
v = np.linspace(-1, 1, 256, dtype=np.float32)
assert np.max(np.abs(m.quantize_q8_k(v) - v)) < .01
assert np.max(np.abs(m.quantize_q8_1(v) - v)) < .01
assert np.isfinite(m.quantize_q8_k(v)).all() and np.isfinite(m.quantize_q8_1(v)).all()
w = np.arange(65 * 8, dtype=np.float32).reshape(65, 8) / 10
x = np.arange(16, dtype=np.float32).reshape(8, 2)
np.testing.assert_allclose(m.products(w, x, lambda a: a, chunk=32), w @ x, rtol=1e-6)
try:
    m.products(w, x[:7], lambda a: a)
    raise AssertionError('bad shape accepted')
except ValueError:
    pass
with tempfile.TemporaryDirectory() as d:
    path = pathlib.Path(d) / 'trace'
    path.write_text('ignore\nGRANITE_TRACE 0 0 sample 1 2 3\n')
    np.testing.assert_array_equal(m.find_vector(path, 0, 'sample', 3), [1, 2, 3])
    try:
        m.find_vector(path, 0, 'sample', 4)
        raise AssertionError('bad trace length accepted')
    except ValueError:
        pass
print('Granite projection analysis tests passed')
