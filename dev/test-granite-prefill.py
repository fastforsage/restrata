#!/usr/bin/env python3
import importlib.util
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('prefill', root / 'scripts/check-granite-prefill.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class FakeEngine:
    batches = []
    mismatch = False
    def __init__(self, *args, prompt_batch, **kwargs):
        self.batch = prompt_batch
        self.batches.append(prompt_batch)
    def request(self, ids, limit):
        assert limit == 8
        return [int(ids.split(',')[0]) + int(self.mismatch and self.batch == 32)], 0, 'stop'
    def close(self):
        pass

with tempfile.TemporaryDirectory() as folder:
    m.run('service', 'image', 'model', 'name', folder, FakeEngine)
    assert FakeEngine.batches == [1, 32]
    FakeEngine.mismatch = True
    try:
        m.run('service', 'image', 'model', 'name', folder, FakeEngine)
    except RuntimeError as exc:
        assert 'outputs differ' in str(exc)
    else:
        raise AssertionError('mismatch not detected')
print('Granite prefill comparison harness tests passed')
