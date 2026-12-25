#!/usr/bin/env python3
"""Synthetic fixture orchestration with a fake test process, never a GPU."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile

if len(sys.argv) != 2:
    raise SystemExit('usage: test-nemotron-fixture-run.py <PolyStrata checkout>')
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('fixture_runner', root/'dev/nemotron-fixture-run.py')
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
with tempfile.TemporaryDirectory() as d:
    temp = Path(d)
    executable = temp/'fake-runner'
    executable.write_text('#!/usr/bin/env python3\nimport os,sys\nassert sys.argv[1]=="--fixture"\n'
                          'assert os.path.getsize(sys.argv[2])>10_000_000_000\n'
                          'assert os.stat(sys.argv[2]).st_blocks*512<64*1024*1024\n'
                          'print("fake runner inspected sparse fixture", flush=True)\n')
    executable.chmod(0o755)
    os.environ['TMPDIR'] = d
    tempfile.tempdir = None
    mod.run_fixture(Path(sys.argv[1])/'terminal/tools', executable)
    assert list(temp.iterdir()) == [executable], 'temporary GGUF was not cleaned up'
print('synthetic fixture lifecycle and cleanup OK; fake GPU runner only')
