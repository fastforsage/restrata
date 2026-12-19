#!/usr/bin/env python3
import ast
import pathlib
import subprocess
import sys
import tempfile
import shutil
from unittest.mock import patch
import importlib.util
import json
from types import SimpleNamespace

root = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('tokcheck', root / 'scripts/check-granite-tokenizer.py')
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
rows = [{'text': 'hello', 'special': bool(i % 2), 'ids': [1, 2]} for i in range(20)]
def command(args, **kwargs):
    if '/vectors.py' in args: return SimpleNamespace(stdout='TOKENIZER_VECTORS ' + json.dumps(rows))
    return SimpleNamespace(stdout='1,2\n')
with patch.object(m.subprocess, 'run', side_effect=command):
    m.run('s', 'g', 'c', 'model')
def mismatch(args, **kwargs):
    if '/vectors.py' in args: return SimpleNamespace(stdout='TOKENIZER_VECTORS ' + json.dumps(rows))
    return SimpleNamespace(stdout='3\n')
try:
    with patch.object(m.subprocess, 'run', side_effect=mismatch): m.run('s', 'g', 'c', 'model')
except ValueError: pass
else: raise AssertionError('different IDs accepted')

if len(sys.argv) > 1:
    source = pathlib.Path(sys.argv[1])
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        target = tmp / 'terminal/tools/strata_tokenizer.py'
        target.parent.mkdir(parents=True)
        shutil.copy(source / 'terminal/tools/strata_tokenizer.py', target)
        server = tmp / 'terminal/serve/server.py'
        server.parent.mkdir(parents=True)
        shutil.copy(source / 'terminal/serve/server.py', server)
        shutil.copy(source / 'terminal/serve/frontend.py', tmp / 'terminal/serve/frontend.py')
        shutil.copy(source / 'terminal/serve/models.py', tmp / 'terminal/serve/models.py')
        subprocess.run(['git', 'apply', '--check', str(root / 'poly-granite-tokenizer.patch')], cwd=tmp, check=True)
        subprocess.run(['git', 'apply', str(root / 'poly-granite-tokenizer.patch')], cwd=tmp, check=True)
        module = ast.parse(target.read_text())
        assignments = {t.id: n.value for n in module.body if isinstance(n, ast.Assign)
                       for t in n.targets if isinstance(t, ast.Name)}
        patterns = assignments['PRE_PATTERNS']
        dbrx = next(v for k, v in zip(patterns.keys, patterns.values) if isinstance(k, ast.Constant) and k.value == 'dbrx')
        assert isinstance(dbrx, ast.Name) and dbrx.id == 'GLM4_PATTERN'
        assert 'dbrx' not in ast.literal_eval(assignments['IGNORE_MERGES'])
print('Granite dbrx tokenizer patch and comparison tests passed')
