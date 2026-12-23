#!/usr/bin/env python3
"""Offline tests for strict selected-logit comparison; no actual model."""
from pathlib import Path
import subprocess
import sys
import tempfile
root=Path(__file__).resolve().parents[1]
script=root/'scripts/compare-nemotron-logits.py'
with tempfile.TemporaryDirectory() as tmp:
    a=Path(tmp)/'a'; b=Path(tmp)/'b'
    def test(expected,aa,bb,atol='0.01',rtol='0'):
        a.write_text(aa); b.write_text(bb)
        r=subprocess.run([sys.executable,str(script),str(a),str(b),'--atol',atol,'--rtol',rtol],capture_output=True,text=True)
        assert r.returncode==expected,(r.returncode,r.stdout,r.stderr)
    good='LOGIT 0 0 7 9 1.0\nLOGIT 1 0 7 9 1.0\n'
    test(0,good,good)
    test(0,good,good.replace('1.0','1.001'))
    test(1,good,good.replace('1.0','1.1'))
    test(2,good,good.replace(' 9 ', ' 8 '))
    test(2,good,good.replace('1.0','nan'))
    test(2,good,'other output\n')
    test(2,good,good,atol='nan')
print('Nemotron selected-logit comparison offline tests: OK')
