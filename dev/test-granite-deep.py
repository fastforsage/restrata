#!/usr/bin/env python3
import contextlib
import importlib.util
import io
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('deep', root / 'scripts/check-granite-deep.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
assert m.context_sizes('256,1024,2048') == [256, 1024, 2048]
for value in ('', '12', '32,32', '9999', '32,x', '32,33,34,35,36'):
    try: m.context_sizes(value)
    except ValueError: continue
    raise AssertionError(value)
class Fake:
    scenario = 'pass'
    def __init__(self, service, image, model, name, folder, tag, **kwargs):
        self.tag, self.n = tag, 0
    def request(self, ids, limit):
        self.n += 1
        if self.tag.endswith('fresh'):
            return ([8] if self.scenario == 'bad-cold' else [7], 0, 'length')
        if self.n == 1: return [1], 0, 'length'
        if self.n == 2: return [7], 0 if self.scenario == 'no-reuse' else 31, 'length'
        if self.n == 3: return [4], 0, 'length'
        return ([9] if self.scenario == 'bad-reset' else [1], 0, 'length')
    def close(self): pass
for scenario, expected in [('pass', 'PASS context=32'), ('no-reuse', 'INCONCLUSIVE'), ('bad-cold', None), ('bad-reset', None)]:
    Fake.scenario = scenario
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as output:
        try: m.run('service', 'gpu', 'model', 'name', tmp, [32], engine_class=Fake)
        except RuntimeError:
            assert expected is None
        else:
            assert expected and expected in output.getvalue()
            assert Path(tmp, 'deep-summary.txt').exists()
print('Granite deep diagnostic tests passed')
class RetrievalFake:
    def __init__(self, *args, **kwargs): pass
    def request(self, ids, limit): return [1, 2], 0, 'stop'
    def close(self): pass
def fake_text(service, cpu, model, op, value):
    return ','.join(['1'] * 600) if op == 'prompt' else 'COBALT-7429'
with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as out:
    m.retrieval('s', 'g', 'c', 'm', 'n', tmp, engine_class=RetrievalFake, text_tool=fake_text)
    assert 'RETRIEVAL MATCH' in out.getvalue()
    assert 'RETRIEVAL MATCH' in Path(tmp, 'deep-summary.txt').read_text()
print('Granite retrieval diagnostic tests passed')
