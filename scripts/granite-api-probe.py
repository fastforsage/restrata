#!/usr/bin/env python3
"""Run only inside an isolated diagnostic container: no published port or writable user volumes."""
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def emit(name, status, detail):
    print('ACCEPTANCE ' + json.dumps({'name': name, 'status': status, 'detail': detail}, ensure_ascii=False), flush=True)


def http(path, data=None):
    request = urllib.request.Request('http://127.0.0.1:18085' + path,
        None if data is None else json.dumps(data).encode(),
        headers={'Content-Type': 'application/json'}, method='GET' if data is None else 'POST')
    with urllib.request.urlopen(request, timeout=600) as response:
        raw = response.read(2_000_000)
        if response.status != 200: raise RuntimeError(f'HTTP {response.status}')
        return raw


def chat(prompt):
    data = {'model': 'granite-diagnostic', 'messages': [{'role': 'user', 'content': prompt}],
            'temperature': 0, 'max_tokens': 96, 'stream': False}
    result = json.loads(http('/v1/chat/completions', data))
    content = result['choices'][0]['message'].get('content')
    if not isinstance(content, str) or not content.strip():
        # This diagnostic uses only fixed local prompts, and distinguishes an
        # answer misclassified as reasoning from no generated output at all.
        raise RuntimeError('empty API content; response=' + json.dumps(result, ensure_ascii=False)[:2000])
    return content


def main(model):
    tmp = Path('/tmp/granite-api-probe')
    tmp.mkdir(exist_ok=True)
    py = '/workspace/.venv/bin/python'
    root = '/workspace/terminal'
    subprocess.run([py, root + '/tools/strata_tokenizer.py', '--gguf', model, '--out', str(tmp)],
                   check=True, timeout=600)
    emit('api_setup', 'PASS', 'tokenizer pack extracted in isolated container')
    cfg = {'exe': '/usr/local/bin/strata-poly', 'cwd': root, 'model_name': 'granite-diagnostic',
           'tokenizer': str(tmp / 'tokenizer'), 'log': str(tmp / 'engine.log'),
           'args': ['--model', model, '--max-context', '1024', '--window', '1', '--no-draft'],
           'env': {'RESTRATA_EXPERIMENTAL_GRANITE': '1'}}
    config = tmp / 'strata-granite-diagnostic.json'
    config.write_text(json.dumps(cfg), encoding='utf-8')
    server = subprocess.Popen([py, root + '/serve/server.py', '--engine', 'strata', '--config', str(config),
                               '--host', '127.0.0.1', '--port', '18085', '--no-api-key'],
                              cwd=root, env={**os.environ, 'RESTRATA_EXPERIMENTAL_GRANITE': '1'},
                              start_new_session=True)
    try:
        deadline = time.monotonic() + 900
        while True:
            if server.poll() is not None: raise RuntimeError(f'server exited: {server.returncode}')
            try: http('/health'); break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline: raise RuntimeError('server startup exceeded 15 minutes')
                time.sleep(3)
        emit('api_health', 'PASS', 'isolated server /health responds')
        try:
            page = http('/')
            if b'<html' not in page.lower(): raise ValueError('root is not HTML')
            emit('ui_page', 'PASS', 'HTML loaded; browser interactions not checked')
        except Exception as e: emit('ui_page', 'FAIL', str(e))
        try:
            models = json.loads(http('/api/models'))
            text = json.dumps(models, ensure_ascii=False)
            emit('api_registry', 'WARN',
                 'registry response requires manual inspection (experimental Granite): ' + text[:1000])
        except Exception as e: emit('api_registry', 'FAIL', str(e))
        a = 'Ответь одним числом: сколько будет 17 умножить на 23?'
        b = 'Say hello in English in one sentence.'
        try:
            first = chat(a); other = chat(b); again = chat(a)
            print('API answers:', json.dumps({'A1': first, 'B': other, 'A2': again}, ensure_ascii=False), flush=True)
            emit('api_chat', 'PASS', 'three non-empty API responses')
            emit('api_repeat', 'PASS' if first == again else 'FAIL', 'greedy A/B/A response comparison')
            emit('api_arithmetic', 'PASS' if '391' in first else 'WARN', 'answer contains 391' if '391' in first else 'answer needs review: ' + first[:200])
        except Exception as e:
            emit('api_chat', 'FAIL', str(e)); emit('api_repeat', 'SKIP', 'API chat failed')
        try:
            unloaded = json.loads(http('/unload', {}))
            loaded = json.loads(http('/load', {}))
            if unloaded.get('status') not in ('unloaded', 'already_unloaded') or loaded.get('status') != 'loaded':
                raise RuntimeError(f'unexpected responses: {unloaded} {loaded}')
            after = chat(a)
            emit('api_reload', 'PASS' if 'first' in locals() and after == first else 'WARN',
                 f'unload/load and post-reload response: {after[:200]}')
        except Exception as e: emit('api_reload', 'FAIL', str(e))
        emit('ui_browser', 'SKIP', 'browser click-through and production UI enablement not tested')
        emit('model_switch', 'SKIP', 'switching between two installed models not tested in isolated container')
    finally:
        if server.poll() is None:
            os.killpg(server.pid, signal.SIGTERM)
            try: server.wait(timeout=120)
            except subprocess.TimeoutExpired:
                os.killpg(server.pid, signal.SIGKILL); server.wait()


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2: raise ValueError('usage: granite-api-probe.py MODEL')
        main(sys.argv[1])
    except Exception as e:
        emit('api_setup', 'FAIL', str(e))
        sys.exit(1)
