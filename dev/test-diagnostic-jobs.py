#!/usr/bin/env python3
"""Worker tests use fake executables; never run a GPU kernel."""
import os
from pathlib import Path
import sys
import tempfile
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from diagnostic_jobs import DiagnosticJobs


def wait(job):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = job.snapshot()
        if result['state'] != 'running': return result
        time.sleep(.01)
    raise AssertionError('worker did not finish')

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    def script(name, body):
        p = root / name; p.write_text('#!/bin/sh\n' + body + '\n'); p.chmod(0o755); return str(p)
    ok = script('ok', 'echo detail; exit 0')
    bad = script('bad', 'echo failure >&2; exit 7')
    slow = script('slow', 'echo begun; exec sleep 30')
    job = DiagnosticJobs((('good', ok), ('bad', bad), ('missing', str(root/'none'))), timeout=1)
    assert job.start() and not job.start()
    r = wait(job)
    assert [x['status'] for x in r['results']] == ['PASS', 'FAIL', 'ERROR']
    assert 'detail' in r['log'] and 'failure' in r['log'] and '[SKIP]' in r['log']
    assert not job.stop()
    job = DiagnosticJobs((('slow', slow),), timeout=.1)
    assert job.start(); assert wait(job)['results'][0]['status'] == 'TIMEOUT'
    job = DiagnosticJobs((('slow', slow),), timeout=30)
    assert job.start(); assert job.stop()
    assert wait(job)['state'] == 'cancelled'
    # A killed child may leave files: its worker-owned TMPDIR must still vanish.
    marker = root / 'tmpdir-name'
    creating = script('creating', 'echo "$TMPDIR" > "' + str(marker) + '"; touch "$TMPDIR/leftover"; exec sleep 30')
    job = DiagnosticJobs((('creating', creating),), timeout=30)
    assert job.start()
    deadline = time.monotonic() + 5
    while not marker.exists() and time.monotonic() < deadline: time.sleep(.01)
    assert marker.exists(); owned = Path(marker.read_text().strip()); assert owned.exists()
    assert job.stop(); assert wait(job)['state'] == 'cancelled'; assert not owned.exists()
    flood = script('flood', 'head -c 100000 /dev/zero | tr "\\000" x')
    job = DiagnosticJobs((('flood', flood),), timeout=5, log_limit=1024)
    assert job.start(); r = wait(job)
    assert r['results'][0]['status'] == 'PASS' and len(r['log']) <= 1024
print('diagnostic jobs: serial fixed commands, errors, timeout, cancellation, bounded log OK; no GPU executed')
