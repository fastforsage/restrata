#!/usr/bin/env python3
import contextlib
import importlib.util
import io
import re
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('stress', root / 'scripts/check-granite-stress.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
for position in m.POSITIONS:
    prompt, expected = m.make_case(40, position, 'ru')
    assert prompt.count(expected) == 1
    assert len(re.findall(r'^Record \d{4}:', prompt, flags=re.M)) == 40
    assert m.make_case(40, position, 'ru') == (prompt, expected)

class Fake:
    scenario = 'pass'
    def __init__(self, *args, **kwargs): self.tag, self.n = args[-1], 0
    def request(self, ids, limit):
        self.n += 1
        if self.tag.endswith('fresh'):
            return ([3] if self.scenario == 'bad-cold' else [2], 0, 'length')
        if self.n == 1: return [1], 0, 'length'
        if self.n == 2: return [2], 0 if self.scenario == 'no-reuse' else 499, 'length'
        if self.n == 3: return [7], 0, 'length'
        return ([8] if self.scenario == 'bad-reset' else [1], 0, 'length')
    def close(self): pass

def tool(service, cpu, model, op, value):
    return ','.join(['1'] * 500) if op == 'prompt' else 'valid answer'
for scenario, target in [('pass', 'long_prefix_reused=1/1'), ('no-reuse', 'INCONCLUSIVE'),
                         ('bad-cold', None), ('bad-reset', None)]:
    Fake.scenario = scenario
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as output:
        try: m.run('service', 'gpu', 'cpu', 'model', 'name', tmp, engine_class=Fake,
                   text_tool=tool, sizes=(40,), positions=('start',))
        except RuntimeError: assert target is None
        else:
            assert target and target in output.getvalue()
            assert Path(tmp, 'stress-summary.txt').is_file()
            assert Path(tmp, 'stress-40-start-prompt.txt').is_file()
print('Granite varied-context stress tests passed')
