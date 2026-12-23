#!/usr/bin/env python3
"""Check oracle argument validation without loading any model."""
from pathlib import Path
import subprocess
import sys
if len(sys.argv)!=2:
    raise SystemExit('usage: test-nemotron-reference-cli.py <oracle binary>')
binary=str(Path(sys.argv[1]).resolve())
for args in [[],['missing','1,','2'],['missing','-1','2'],['missing','1','131072'],
             ['missing',','.join(['1']*9),'2'],['missing','1',','.join(['1']*33)], ['missing','1','2','--bad']]:
    result=subprocess.run([binary]+args,capture_output=True,text=True)
    assert result.returncode==2,(args,result.returncode,result.stderr)
print('Nemotron reference CLI validation: OK (no model loaded)')
