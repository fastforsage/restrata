#!/usr/bin/env python3
"""Exercise the actual tag-selection script without publishing an image."""
import os
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
s = (root/'.github/workflows/build.yml').read_text()
block = s.split('      - name: Determine publish mode', 1)[1]
block = block.split('        run: |\n', 1)[1].split('\n      - name:', 1)[0]
script = '\n'.join(line[10:] for line in block.splitlines())
cases = [
    ('push', 'arena/test', '', '', 'restrata-gfx906:ci'),
    ('workflow_dispatch', 'arena/test', 'true', 'true', 'tester/restrata-gfx906:webdiag-'),
    ('workflow_dispatch', 'arena/test', 'true', 'false', 'restrata-gfx906:ci'),
    ('workflow_dispatch', 'arena/test', 'false', 'true', 'restrata-gfx906:ci'),
    ('workflow_dispatch', 'feature/test', 'true', 'true', 'restrata-gfx906:ci'),
    ('push', 'main', '', '', 'tester/restrata-gfx906:latest'),
]
for event, branch, dispatch, publish, expected in cases:
    with tempfile.NamedTemporaryFile() as out:
        env = {**os.environ, 'HAS_DOCKERHUB_CREDS': 'true', 'DOCKERHUB_USER': 'tester',
               'DISPATCH_PUSH': dispatch, 'DISPATCH_DIAGNOSTIC': publish,
               'GITHUB_EVENT_NAME': event, 'GITHUB_REF_NAME': branch, 'GITHUB_OUTPUT': out.name}
        subprocess.run(['bash', '-eu', '-c', script], env=env, cwd=root, check=True)
        result = Path(out.name).read_text()
        assert 'primary_tag=' + expected in result, (event, branch, result)
        if branch.startswith('arena/'):
            assert ':latest' not in result and ':sha-' not in result
print('workflow publication: arena requires explicit dispatch and never publishes latest')
