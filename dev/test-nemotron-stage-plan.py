#!/usr/bin/env python3
"""Test GGUF-to-staging bridge with sparse synthetic weights and a HIP shim."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
root=Path(__file__).resolve().parents[1]
if len(sys.argv) not in (3, 4): raise SystemExit('usage: test-nemotron-stage-plan.py <host-binary> <PolyStrata checkout> [gpu-binary]')
binary=str(Path(sys.argv[1]).resolve())
with tempfile.TemporaryDirectory() as tmp:
    generator_spec=importlib.util.spec_from_file_location('fixture_runner',root/'dev/nemotron-fixture-run.py')
    generator=importlib.util.module_from_spec(generator_spec); generator_spec.loader.exec_module(generator)
    path=generator.make_fixture(Path(tmp)/'synthetic.gguf',Path(sys.argv[2])/'terminal/tools')
    subprocess.run([binary,str(path)],check=True)
    if len(sys.argv)==4:
        subprocess.run([str(Path(sys.argv[3]).resolve()), "--fixture", str(path)],check=True)
