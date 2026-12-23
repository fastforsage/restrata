#!/usr/bin/env python3
"""The download-only GGUF must not be chosen as the default bootstrap model."""
import ast
import pathlib
import re
import tempfile
import textwrap

root = pathlib.Path(__file__).resolve().parents[1]
name = 'NVIDIA-Nemotron-3.5-Lightning-30B-A3B-Q4_0.gguf'
for filename in ('entrypoint.sh', 'docker-compose.run.yml'):
    src = (root / filename).read_text()
    start = src.index('def find_gguf(')
    end = src.index('\n\n', start)
    function = textwrap.dedent(src[start:end])
    env = {'pathlib': pathlib, 're': re}
    exec(compile(ast.parse(function), filename, 'exec'), env)
    with tempfile.TemporaryDirectory() as tmp:
        folder = pathlib.Path(tmp)
        (folder / name).touch()
        assert env['find_gguf'](folder) is None, filename
        fallback = folder / 'z-supported.gguf'
        fallback.touch()
        assert env['find_gguf'](folder) == fallback, filename
print('Nemotron download-only auto-selection: OK')
