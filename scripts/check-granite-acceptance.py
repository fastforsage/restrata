#!/usr/bin/env python3
"""Acceptance evidence collector: independent CLI and isolated API runs, with explicit gaps."""
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHELL = ROOT / 'scripts/check-granite.sh'


def evaluate(cli, api, cli_rc, api_rc, service_ok, resource, text="", text_rc=None, health_before=None, health_after=None):
    rows = []
    def add(name, status, detail, action): rows.append({'test': name, 'status': status, 'detail': detail, 'action': action})
    def marker(name, pattern, detail, action):
        add(name, 'PASS' if re.search(pattern, cli, re.M) else 'SKIP', detail, action)
    add('CLI suite completion', 'PASS' if cli_rc == 0 else 'FAIL', f'exit={cli_rc}',
        'Inspect CLI log; later CLI checks may not have run.')
    marker('A/B/A token state', r'^A1 == A2: tokens and finish match\.', 'same output on one short A/B/A sequence', 'Inspect lifecycle log.')
    match = re.search(r'top-1 matches: (\d+)/(\d+)', cli)
    add('CPU/GPU 16-step comparison', 'REVIEW' if match else 'SKIP',
        f'top-1={match.group(1)}/{match.group(2)}; no approved numerical thresholds' if match else 'not completed',
        'Review probabilities and define model-level tolerance; full logits and varied prompts not compared.')
    marker('short-prefix restore', r'^PREFIX PASS:', 'warm and fresh generated tokens match', 'Inspect prefix logs; inconclusive if reuse did not occur.')
    for n in (256, 1024, 2048):
        marker(f'synthetic context {n}', rf'^PASS context={n}:', 'A/B/A and long prefix token match', 'Review context and prefix logs.')
    if 'RETRIEVAL MATCH:' in cli:
        add('Russian retrieval', 'PASS', 'one long-context probe found expected code', 'Run broader quality evaluations.')
    elif 'RETRIEVAL NO EXACT MATCH:' in cli:
        add('Russian retrieval', 'REVIEW', 'expected code not found in one answer', 'Review answer and compare CPU.')
    else: add('Russian retrieval', 'SKIP', 'not completed', 'Inspect CLI log.')
    st = re.search(r'^SUMMARY cases=(\d+) answer_contains_expected=(\d+)/(\d+) continuation_equal=(\d+)/(\d+) long_prefix_reused=(\d+)/(\d+)', cli, re.M)
    if st:
        cases, found, total, equal, equal_total, reused, reuse_total = map(int, st.groups())
        add('varied long contexts', 'PASS' if cases == total == equal_total == reuse_total == found == equal == reused == 9 else 'REVIEW',
            f'answer contains expected={found}/{total}, continuation equal={equal}/{equal_total}, long reuse={reused}/{reuse_total}',
            'Review missed answers or insufficient reuse in stress-summary.txt; compare failures with CPU.')
    else: add('varied long contexts', 'SKIP', 'stress suite did not finish', 'Inspect stress logs and retry missing cases.')
    for lang in ('en', 'ru'):
        result = re.search(rf'^TEXT PARITY RESULT {lang}: (.*)$', text, re.M)
        add(f'real-prompt CPU/GPU {lang}', 'REVIEW' if result else 'SKIP',
            result.group(1) if result else f'not completed (stage exit={text_rc})',
            'Review top-10; full logits and acceptance tolerances are not established.')
    if text_rc not in (None, 0):
        add('real-prompt comparison execution', 'FAIL', f'exit={text_rc}', 'Inspect text parity log and container logs.')
    add('free-text quality', 'REVIEW' if '[russian]' in cli and '[code]' in cli else 'SKIP',
        'English, Russian, arithmetic and code require manual evaluation' if '[russian]' in cli else 'not completed',
        'Review answers.txt, truncation and correctness; no automated quality verdict.')
    parsed = {}
    for line in api.splitlines():
        if line.startswith('ACCEPTANCE '):
            try:
                row = json.loads(line[len('ACCEPTANCE '):])
                if row.get('status') in ('PASS', 'FAIL', 'WARN', 'SKIP'): parsed[row['name']] = row
            except (ValueError, KeyError, TypeError): pass
    add('isolated API probe completion', 'PASS' if api_rc == 0 else 'FAIL', f'exit={api_rc}',
        'Inspect isolated API log, server startup and tokenizer errors.')
    for name in ('api_setup', 'api_health', 'ui_page', 'api_registry', 'api_chat', 'api_repeat', 'api_arithmetic', 'api_reload', 'api_tool_auto', 'api_tool_reply', 'api_rag_documents', 'api_late_system', 'api_stream_text', 'api_tool_stream', 'ui_browser', 'model_switch'):
        row = parsed.get(name, {'status': 'SKIP', 'detail': 'not reached'})
        status = 'REVIEW' if row['status'] == 'WARN' else row['status']
        add(name, status, str(row.get('detail', ''))[:500],
            'Inspect isolated API log; browser and production model-switch tests need a separate controlled test.')
    add('memory telemetry', 'REVIEW' if resource.get('samples', 0) else 'SKIP',
        json.dumps(resource, ensure_ascii=False), 'System-wide 5-second samples, not exact peaks or per-process attribution.')
    add('production service restored', 'PASS' if service_ok is True else 'FAIL' if service_ok is False else 'SKIP',
        'running state compared to initial state' if service_ok is not None else 'unable to inspect initial or final state',
        'If it was running before, inspect docker and restart the service manually if needed.')
    health_status = ('PASS' if health_before == 'http_200' and health_after == 'http_200'
                     else 'FAIL' if health_before == 'http_200' and health_after != 'http_200'
                     else 'SKIP')
    add('production health restored', health_status,
        f'/health before={health_before or "not checked"}, after={health_after or "not checked"}',
        'HTTP /health only; inspect service logs and configuration if unavailable. Does not prove model readiness.')
    add('full logits / maximum context', 'SKIP', 'not tested', 'Compare full logits on real prompts and test the intended maximum context before a stable release.')
    return rows


def running(service):
    p = subprocess.run(['docker', 'inspect', '-f', '{{.State.Running}}', service], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 and p.stdout.strip() in ('true', 'false') else None


def health(service):
    """Read-only, local /health inside the existing service; no auth or model requests."""
    code = ("import os,urllib.request; p=os.environ.get('STRATA_PORT') or '8085'; "
            "r=urllib.request.urlopen('http://127.0.0.1:'+p+'/health', timeout=3); "
            "print('http_'+str(r.status))")
    try:
        p = subprocess.run(['docker', 'exec', service, '/workspace/.venv/bin/python', '-c', code],
                           capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return 'unavailable'
    return 'http_200' if p.returncode == 0 and p.stdout.strip() == 'http_200' else 'unavailable'


def wait_health(service, seconds=120):
    deadline = time.monotonic() + seconds
    while True:
        result = health(service)
        if result == 'http_200' or time.monotonic() >= deadline:
            return result
        time.sleep(3)

def sample_resources(stop, result):
    values, devices = [], {}
    while not stop.is_set():
        try:
            m = re.search(r'^MemAvailable:\s+(\d+)', Path('/proc/meminfo').read_text(), re.M)
            if m: values.append(int(m.group(1)))
        except OSError: pass
        for path in glob.glob('/sys/class/drm/card[0-9]*/device/mem_info_vram_used'):
            try: devices[path] = max(devices.get(path, 0), int(Path(path).read_text().strip()))
            except (OSError, ValueError): pass
        stop.wait(5)
    result.update(samples=len(values), min_mem_available_kib=min(values) if values else None,
                  max_vram_used_bytes_by_device=devices, interval_seconds=5)


def stage(mode, target, reuse=False):
    print(f'\n=== {mode} ===', flush=True)
    with target.open('w', encoding='utf-8') as out:
        proc = subprocess.Popen(['bash', str(SHELL), mode], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors='replace', bufsize=1,
                                env={**os.environ, 'RESTRATA_GRANITE_ACCEPTANCE_REUSE': '1' if reuse else '0'})
        try:
            for line in proc.stdout:
                out.write(line); out.flush(); print(line, end='', flush=True)
            return proc.wait()
        finally:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=180)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()


def main():
    root = Path(tempfile.mkdtemp(prefix='restrata-granite-acceptance-'))
    service = os.environ.get('GRANITE_SERVICE', 'restrata')
    print(f'Итоговый отчёт и логи: {root}', flush=True)
    print('План: 1) CLI/контекст и восстановление; 2) CPU/GPU текст; '
          '3) токенизатор и изолированный API/tools/RAG/stream; '
          '4) состояние и HTTP /health исходного сервиса; 5) отчёт. '
          'Браузер, переключение разных моделей, полные логиты и максимальный контекст: SKIP.', flush=True)
    before = running(service)
    if before is None: raise RuntimeError('cannot inspect production service; nothing stopped')
    health_before = health(service) if before == 'true' else None
    resource, stop = {}, threading.Event()
    monitor = threading.Thread(target=sample_resources, args=(stop, resource), daemon=True)
    monitor.start()
    try:
        cli_rc = stage('--all', root / 'cli.log')
        current = running(service)
        if current != before:
            (root / 'text.log').write_text('Skipped: production service state not restored after CLI stage.\n')
            text_rc = 1
        else:
            text_rc = stage('--compare-text', root / 'text.log', reuse=cli_rc == 0)
        current = running(service)
        if current != before:
            (root / 'api.log').write_text('API skipped: production service state was not restored.\n')
            api_rc = 1
        else:
            api_rc = stage('--api-isolated', root / 'api.log', reuse=cli_rc == 0)
    finally:
        stop.set(); monitor.join(timeout=10)
    after = running(service)
    ok = None if after is None else before == after
    health_after = wait_health(service) if after == 'true' and health_before == 'http_200' else (health(service) if after == 'true' else None)
    rows = evaluate((root / 'cli.log').read_text(), (root / 'api.log').read_text(), cli_rc, api_rc, ok, resource, (root / 'text.log').read_text(), text_rc, health_before, health_after)
    verdict = 'NOT READY' if any(r['status'] != 'PASS' for r in rows) else 'PASS'
    payload = {'verdict': verdict, 'tests': rows, 'initial_service_running': before, 'final_service_running': after,
               'initial_service_health': health_before, 'final_service_health': health_after,
               'note': 'Diagnostic evidence; even PASS is not proof for all workloads.'}
    (root / 'report.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    lines = [f'# Granite acceptance: {verdict}', '', '| Check | Status | Evidence | Action |', '|---|---|---|---|']
    for r in rows:
        cells = [str(r[k]).replace('|', '/').replace('\n', ' ') for k in ('test', 'status', 'detail', 'action')]
        lines.append('| ' + ' | '.join(cells) + ' |')
    (root / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n' + '\n'.join(lines) + f'\n\nОтчёт: {root}/report.md\nЛоги: {root}', flush=True)
    return 0 if verdict == 'PASS' else 1


if __name__ == '__main__':
    try: sys.exit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as e: sys.exit(f'acceptance failed: {e}')
