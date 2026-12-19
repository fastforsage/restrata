#!/usr/bin/env python3
"""Exercise service restoration and failure paths with a fake Docker CLI."""
import os
import pathlib
import subprocess
import tempfile

root = pathlib.Path(__file__).resolve().parent.parent
with tempfile.TemporaryDirectory() as d:
    tmp = pathlib.Path(d)
    docker = tmp / 'docker'
    docker.write_text('''#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_CALLS"
case "$1" in
  image) exit 0 ;;
  inspect) echo "${FAKE_RUNNING:-true}" ;;
  build) [[ "${FAKE_FAIL:-}" != build ]] ;;
  stop|start|rm) exit 0 ;;
  run)
    if [[ "$*" == *"--entrypoint"* ]]; then
      [[ "${FAKE_FAIL:-}" != gpu ]] || exit 8
      echo 'top 1:0.9'
      echo 'GRANITE_TRACE 0 0 attn_norm 1 2'
    else
      [[ "${FAKE_FAIL:-}" != cpu ]] || exit 7
      echo 'after 1 top 1:0.9'
      echo 'GRANITE_TRACE 0 0 attn_norm 1 2'
    fi ;;
esac
''')
    docker.chmod(0o755)
    def check(running='true', fail=''):
        calls = tmp / 'calls'
        calls.write_text('')
        env = dict(os.environ, PATH=str(tmp) + ':' + os.environ['PATH'], TMPDIR=d,
                   FAKE_CALLS=str(calls), FAKE_RUNNING=running, FAKE_FAIL=fail)
        p = subprocess.run([str(root / 'scripts/check-granite.sh')], env=env,
                           capture_output=True, text=True)
        return p, calls.read_text().splitlines()
    for running, fail in [('true', ''), ('false', ''), ('true', 'cpu'), ('true', 'gpu'), ('true', 'build')]:
        p, calls = check(running, fail)
        assert (p.returncode == 0) == (not fail), (running, fail, p.stdout, p.stderr)
        assert any(c.startswith('stop ') for c in calls) == (running == 'true' and fail != 'build'), calls
        assert any(c.startswith('start ') for c in calls) == (running == 'true' and fail != 'build'), calls
        assert not any('rm -f' in c and 'restrata-granite-check-' not in c for c in calls), calls
    # Long mode must also restore service after both successful and failed runs.
    docker.write_text('''#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open(os.environ['FAKE_CALLS'], 'a') as f: print(' '.join(args), file=f)
cmd = args[0]
if cmd == 'inspect': print('true')
if cmd == 'run':
    gpu = '--entrypoint' in args
    if os.environ.get('FAKE_FAIL') == ('gpu' if gpu else 'cpu'): sys.exit(8)
    d = ' '.join(f'{i}:0.05' for i in range(10))
    if gpu:
        print('top ' + d); print('0')
    else:
        print('after 1 top ' + d); print('after 2 top ' + d); print('greedy 0')
''')
    docker.chmod(0o755)
    for fail in ('', 'cpu', 'gpu'):
        calls = tmp / 'calls'
        calls.write_text('')
        env = dict(os.environ, PATH=str(tmp) + ':' + os.environ['PATH'], TMPDIR=d,
                   FAKE_CALLS=str(calls), FAKE_FAIL=fail)
        p = subprocess.run([str(root / 'scripts/check-granite.sh'), '--long'], env=env,
                           capture_output=True, text=True)
        assert (p.returncode == 0) == (not fail), (fail, p.stdout, p.stderr)
        commands = calls.read_text().splitlines()
        assert any(c.startswith('stop ') for c in commands), commands
        assert any(c.startswith('start ') for c in commands), commands
    # Lifecycle: exercise the same service recovery with a single persistent GPU process.
    docker.write_text('''#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open(os.environ['FAKE_CALLS'], 'a') as f: print(' '.join(args), file=f)
if args[0] == 'inspect': print('true')
if args[0] == 'run':
    assert '--serve' in args and '-i' in args
    data = sys.stdin.read()
    assert data.count('GEN 8') == 3 and data.endswith('QUIT\\n')
    if os.environ.get('FAKE_FAIL'): sys.exit(8)
    for token in (5, 6, 5):
        print('RESUME 0'); print('T', token); print('DONE 1 2 1 1 length 0 0 0')
''')
    docker.chmod(0o755)
    for fail in ('', 'gpu'):
        calls = tmp / 'calls'
        calls.write_text('')
        env = dict(os.environ, PATH=str(tmp) + ':' + os.environ['PATH'], TMPDIR=d,
                   FAKE_CALLS=str(calls), FAKE_FAIL=fail)
        p = subprocess.run([str(root / 'scripts/check-granite.sh'), '--lifecycle'], env=env,
                           capture_output=True, text=True)
        assert (p.returncode == 0) == (not fail), (fail, p.stdout, p.stderr)
        commands = calls.read_text().splitlines()
        assert any(c.startswith('stop ') for c in commands), commands
        assert any(c.startswith('start ') for c in commands), commands
        assert sum(c.startswith('build ') for c in commands) == 1, commands
    # Restore the shell fake used by offline analysis below.
    docker.write_text("#!/usr/bin/env bash\nprintf '%s\\n' \"$*\" >> \"$FAKE_CALLS\"\nexit 0\n")
    docker.chmod(0o755)
    # Offline projection analysis uses the previous logs and never stops service.
    logs = tmp / 'existing-logs'
    logs.mkdir()
    (logs / 'cpu.log').write_text('')
    (logs / 'gpu.log').write_text('')
    calls = tmp / 'calls'
    calls.write_text('')
    env = dict(os.environ, PATH=str(tmp) + ':' + os.environ['PATH'], TMPDIR=d,
               FAKE_CALLS=str(calls), FAKE_RUNNING='true', FAKE_FAIL='')
    p = subprocess.run([str(root / 'scripts/check-granite.sh'), '--analyze', str(logs)],
                       env=env, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    commands = calls.read_text().splitlines()
    assert len(commands) == 1 and commands[0].startswith('run '), commands
    assert not any(c.startswith(('stop ', 'start ', 'build ')) for c in commands), commands
print('Granite diagnostic service restoration tests passed')

# Acceptance image reuse must fail before stopping production if an image is missing.
with tempfile.TemporaryDirectory() as d:
    tmp = pathlib.Path(d)
    docker = tmp / 'docker'
    docker.write_text('''#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_CALLS"
case "$1" in
  inspect) echo true ;;
  image) exit 1 ;;
  *) exit 0 ;;
esac
''')
    docker.chmod(0o755)
    calls = tmp / 'calls'
    env = dict(os.environ, PATH=str(tmp) + ':' + os.environ['PATH'], TMPDIR=d,
               FAKE_CALLS=str(calls), RESTRATA_GRANITE_ACCEPTANCE_REUSE='1')
    p = subprocess.run([str(root / 'scripts/check-granite.sh'), '--api-isolated'], env=env,
                       capture_output=True, text=True)
    commands = calls.read_text().splitlines()
    assert p.returncode != 0 and any(c.startswith('image inspect ') for c in commands), commands
    assert not any(c.startswith('stop ') or c.startswith('run ') for c in commands), commands
print('Granite acceptance image reuse safety test passed')
