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
Fake.scenario = 'pass'
with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as output:
    m.main('service', 'gpu', 'cpu', 'model', 'name', tmp, prefix_only=True)
    assert 'PREFIX PASS' in output.getvalue()
    assert '[test]' not in output.getvalue()
print('Granite unattended diagnostics tests passed')

# Exercise actual subprocess shutdown: this fake engine only exits after both
# QUIT and EOF. Keeping stdin open used to hang the unattended run.
import os
import stat
import subprocess
import sys
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / 'docker'
    exe.write_text('#!' + sys.executable + '\nimport sys\ns = sys.stdin.read()\nsys.exit(0 if s == "QUIT\\n" else 9)\n')
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    env_path = os.environ['PATH']
    os.environ['PATH'] = tmp + os.pathsep + env_path
    try:
        # main() above uses a Fake; restore the real Engine for this protocol test.
        spec2 = importlib.util.spec_from_file_location('overnight_real', root / 'scripts/check-granite-overnight.py')
        real = importlib.util.module_from_spec(spec2)
        spec2.loader.exec_module(real)
        engine = real.Engine('s', 'g', 'model', 'name', Path(tmp), 'shutdown')
        engine.close()
        assert engine.proc.returncode == 0
    finally:
        os.environ['PATH'] = env_path
print('Granite serve shutdown EOF test passed')
