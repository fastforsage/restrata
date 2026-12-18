#!/usr/bin/env python3
import contextlib
import importlib.util
import io
import os
import stat
import sys
import tempfile
from pathlib import Path
root = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('textparity', root / 'scripts/check-granite-text-parity.py')
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.tools.text_tool = lambda *args: '1,2,3'
with tempfile.TemporaryDirectory() as tmp:
    docker = Path(tmp) / 'docker'
    docker.write_text('#!' + sys.executable + '''
import sys
p = ' '.join(f'{i}:0.05' for i in range(10))
if '--entrypoint' in sys.argv: print('top ' + p)
else: print('after 3 top ' + p)
''')
    docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
    old = os.environ['PATH']; os.environ['PATH'] = tmp + os.pathsep + old
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            m.run('service', 'gpu', 'cpu', 'model', 'name', tmp)
        assert 'TEXT PARITY RESULT en:' in out.getvalue()
        assert 'TEXT PARITY RESULT ru:' in out.getvalue()
        assert (Path(tmp) / 'text-parity-ru-gpu.log').exists()
    finally: os.environ['PATH'] = old
print('Granite text parity orchestration tests passed')
