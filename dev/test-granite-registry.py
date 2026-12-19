#!/usr/bin/env python3
"""Registry must allow only opted-in Granite configs and keep missing-file errors."""
import importlib.util
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

root = pathlib.Path(__file__).resolve().parent.parent
source = pathlib.Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as d:
    tmp = pathlib.Path(d)
    for name in ('terminal/serve/models.py', 'terminal/serve/server.py', 'terminal/serve/frontend.py', 'terminal/tools/strata_tokenizer.py'):
        dest = tmp / name; dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source / name, dest)
    subprocess.run(['git', 'apply', str(root / 'poly-granite-tokenizer.patch')], cwd=tmp, check=True)
    spec = importlib.util.spec_from_file_location('granite_registry', tmp / 'terminal/serve/models.py')
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    mod._gguf = lambda path: {'backend':'granitehybrid', 'runnable':False, 'display_name':'Granite',
        'size_label':'32B-A9B', 'types':{}, 'mtp':False, 'parts':1, 'dense_bytes':1, 'expert_bytes':2}
    exe = tmp / 'strata-poly'; exe.touch()
    model = tmp / 'model.gguf'; model.touch()
    tok = tmp / 'tokenizer'; tok.mkdir(); (tok / 'vocab.json').touch()
    path = tmp / 'strata-granite.json'
    cfg = {'exe':str(exe), 'args':['--model',str(model)], 'tokenizer':str(tok),
           'env':{'RESTRATA_EXPERIMENTAL_GRANITE':'1'}}
    def entry():
        path.write_text(json.dumps(cfg)); return mod.describe(path)
    e = entry(); assert e['status'] == 'available' and e['problem'] is None, e
    cfg['env'] = {}; assert entry()['status'] == 'unavailable'
    cfg['env'] = {'RESTRATA_EXPERIMENTAL_GRANITE':'1'}
    cfg['exe'] = str(tmp / 'missing')
    assert 'engine is missing' in entry()['problem']
    cfg['exe'] = str(exe); (tok / 'vocab.json').unlink()
    assert 'tokenizer is missing' in entry()['problem']
    assert not entry()['status'] == 'available'
print('Granite model registry opt-in and missing-resource tests passed')
