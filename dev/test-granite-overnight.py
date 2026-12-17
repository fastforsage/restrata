#!/usr/bin/env python3
import contextlib
import importlib.util
import io
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('overnight', root / 'scripts/check-granite-overnight.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.PROMPTS = [('test', 'prompt', 4)]
m.text_tool = lambda service, image, model, op, value: '1,2' if op == 'prompt' else 'answer'
class Fake:
    scenario = 'pass'
    def __init__(self, service, image, model, name, path, tag): self.tag, self.n = tag, 0
    def request(self, ids, limit):
        self.n += 1
        if self.tag == 'fresh': return ([4] if self.scenario == 'fail' else [3], 0, 'length')
        if self.n == 1: return [2], 0, 'length'
        if self.n == 2: return [3], 0 if self.scenario == 'no-reuse' else 1, 'length'
        return [8], 0, 'stop'
    def close(self): pass
m.Engine = Fake
for scenario, expected in [('pass', 'PREFIX PASS'), ('no-reuse', 'PREFIX INCONCLUSIVE'), ('fail', None)]:
    Fake.scenario = scenario
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as output:
        try: m.main('service', 'gpu', 'cpu', 'model', 'name', tmp)
        except RuntimeError:
            assert scenario == 'fail'
        else:
            assert expected and expected in output.getvalue()
            assert '[test]' in Path(tmp, 'answers.txt').read_text()
print('Granite unattended diagnostics tests passed')
