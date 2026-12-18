#!/usr/bin/env python3
"""Verify all-mode orchestration and service restoration without Docker."""
import os
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parent.parent
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    docker = folder / 'docker'
    docker.write_text('''#!/usr/bin/env bash
printf 'docker %s\\n' "$*" >> "$CALLS"
case "$1" in inspect) echo true ;; run) cat >/dev/null || true ;; esac
exit 0
''')
    docker.chmod(0o755)
    python = folder / 'python3'
    python.write_text('''#!/usr/bin/env bash
printf 'python %s\\n' "$*" >> "$CALLS"
if [[ "$*" == *"--sequence"* ]]; then echo 345,286; fi
if [[ "$*" == *"check-granite-stress.py"* && "${FAIL_STRESS:-}" == 1 ]]; then exit 7; fi
if [[ "$*" == *"check-granite-tokenizer.py"* && "${FAIL_TOKENIZER:-}" == 1 ]]; then exit 8; fi
exit 0
''')
    python.chmod(0o755)
    for fail in ('', '1'):
        calls = folder / 'calls'
        calls.write_text('')
        env = dict(os.environ, PATH=tmp + ':' + os.environ['PATH'], TMPDIR=tmp,
                   CALLS=str(calls), FAIL_STRESS=fail)
        p = subprocess.run(['bash', str(root / 'scripts/check-granite.sh'), '--all'],
                           env=env, capture_output=True, text=True, timeout=30)
        assert (p.returncode == 0) == (not fail), (p.stdout, p.stderr)
        log = calls.read_text()
        assert 'docker stop ' in log and 'docker start ' in log
        for file in ('check-granite-lifecycle.py', 'compare-granite-long.py',
                     'check-granite-overnight.py', 'check-granite-deep.py', 'check-granite-stress.py'):
            assert file in log, (file, log)
    calls = folder / 'calls'
    calls.write_text('')
    env = dict(os.environ, PATH=tmp + ':' + os.environ['PATH'], TMPDIR=tmp, CALLS=str(calls))
    p = subprocess.run(['bash', str(root / 'scripts/check-granite.sh'), '--api-isolated'],
                       env=env, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, (p.stdout, p.stderr)
    log = calls.read_text()
    assert 'docker stop ' in log and 'docker start ' in log
    assert '--volumes-from restrata:ro' in log and 'granite-api-probe.py:ro' in log
    assert ' -p ' not in log and '--publish' not in log
    calls.write_text('')
    env['FAIL_TOKENIZER'] = '1'
    p = subprocess.run(['bash', str(root / 'scripts/check-granite.sh'), '--api-isolated'],
                       env=env, capture_output=True, text=True, timeout=30)
    assert p.returncode != 0
    log = calls.read_text()
    assert 'check-granite-tokenizer.py' in log
    assert 'docker stop ' not in log and 'docker start ' not in log
print('Granite all-mode orchestration and restoration tests passed')
