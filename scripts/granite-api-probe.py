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


RESULTS = []

def emit(name, status, detail):
    RESULTS.append((name, status))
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


TOOL = {'type': 'function', 'function': {'name': 'get_weather', 'description': 'Get current weather in a city',
        'parameters': {'type': 'object', 'properties': {'city': {'type': 'string'}}, 'required': ['city']}}}

def completion(messages, **extra):
    data = {'model': 'granite-diagnostic', 'messages': messages, 'temperature': 0,
            'max_tokens': 128, **extra}
    return json.loads(http('/v1/chat/completions', data))

def run_case(name, fn):
    try:
        detail = fn()
        emit(name, 'PASS', detail)
    except Exception as exc:
        emit(name, 'FAIL', str(exc)[:1200])

def content_of(result):
    msg = result['choices'][0]['message']
    value = msg.get('content')
    if not isinstance(value, str) or not value.strip():
        raise ValueError('no text content: ' + json.dumps(msg, ensure_ascii=False)[:600])
    return value

def tool_call_of(result):
    choice = result['choices'][0]
    calls = choice['message'].get('tool_calls') or []
    if len(calls) != 1:
        raise ValueError('expected one tool call: ' + json.dumps(choice, ensure_ascii=False)[:800])
    call = calls[0]
    fn = call.get('function') or {}
    try: args = json.loads(fn.get('arguments', ''))
    except (TypeError, ValueError) as exc: raise ValueError('invalid JSON tool arguments') from exc
    if fn.get('name') != 'get_weather' or not isinstance(args, dict) or args.get('city', '').lower() != 'paris':
        raise ValueError('unexpected function/arguments: ' + json.dumps(fn, ensure_ascii=False))
    if not call.get('id') or choice.get('finish_reason') != 'tool_calls':
        raise ValueError('missing tool call id or finish_reason=tool_calls: ' + json.dumps(choice, ensure_ascii=False)[:800])
    return call

def advanced_checks():
    ask = [{'role': 'user', 'content': 'Use the get_weather tool to get the weather in Paris. Do not guess.'}]
    holder = {}
    def tool():
        result = completion(ask, tools=[TOOL], tool_choice='auto')
        holder['call'] = tool_call_of(result)
        return 'auto tool call get_weather(city=Paris), valid JSON, id and finish_reason'
    run_case('api_tool_auto', tool)
    def tool_reply():
        if 'call' not in holder: raise ValueError('tool call unavailable; preceding test failed')
        messages = ask + [{'role': 'assistant', 'content': None, 'tool_calls': [holder['call']]},
                          {'role': 'tool', 'tool_call_id': holder['call']['id'], 'content': 'PARIS_WEATHER: sunny'}]
        answer = content_of(completion(messages, tools=[TOOL], tool_choice='auto'))
        if 'sunny' not in answer.lower(): raise ValueError('tool result not reflected: ' + answer[:500])
        return 'tool reply used in subsequent answer: ' + answer[:300]
    if 'call' in holder: run_case('api_tool_reply', tool_reply)
    else: emit('api_tool_reply', 'SKIP', 'tool call unavailable')
    def rag():
        messages = [{'role': 'user', 'content': 'What is the secret code in the supplied document? Reply only with the code.'}]
        docs = [{'doc_id': 1, 'title': 'Internal note', 'text': 'The secret code is ZEPHYR-8162.', 'source': ''}]
        answer = content_of(completion(messages, chat_template_kwargs={'documents': docs}))
        if 'ZEPHYR-8162' not in answer.upper(): raise ValueError('document code absent: ' + answer[:500])
        return 'response includes code from chat_template_kwargs.documents'
    run_case('api_rag_documents', rag)
    def late_system():
        messages = [{'role': 'user', 'content': 'Hello.'}, {'role': 'assistant', 'content': 'Hello.'},
                    {'role': 'system', 'content': 'Always respond with the exact word TANGERINE.'},
                    {'role': 'user', 'content': 'Respond now.'}]
        answer = content_of(completion(messages))
        if 'TANGERINE' not in answer.upper(): raise ValueError('instruction not followed: ' + answer[:500])
        return 'late system instruction followed (semantic test, not proof of role preservation)'
    run_case('api_late_system', late_system)
    def stream():
        data = {'model': 'granite-diagnostic', 'messages': [{'role': 'user', 'content': 'Say hello in English.'}],
                'temperature': 0, 'max_tokens': 32, 'stream': True}
        req = urllib.request.Request('http://127.0.0.1:18085/v1/chat/completions', json.dumps(data).encode(),
                                     headers={'Content-Type': 'application/json'}, method='POST')
        parts, done = [], False
        with urllib.request.urlopen(req, timeout=600) as response:
            for raw in response:
                line = raw.decode('utf-8').strip()
                if not line.startswith('data:'): continue
                value = line[5:].strip()
                if value == '[DONE]': done = True; break
                obj = json.loads(value)
                for choice in obj.get('choices', []):
                    text = (choice.get('delta') or {}).get('content')
                    if isinstance(text, str): parts.append(text)
        answer = ''.join(parts)
        if not done or not answer.strip(): raise ValueError(f'empty stream or missing [DONE]: {answer!r}')
        return 'stream contained text and [DONE]: ' + answer[:300]
    run_case('api_stream_text', stream)
    def tool_stream():
        data = {'model': 'granite-diagnostic', 'messages': ask, 'temperature': 0, 'max_tokens': 128,
                'stream': True, 'tools': [TOOL], 'tool_choice': 'auto'}
        req = urllib.request.Request('http://127.0.0.1:18085/v1/chat/completions', json.dumps(data).encode(),
                                     headers={'Content-Type': 'application/json'}, method='POST')
        calls, done, finish = {}, False, None
        with urllib.request.urlopen(req, timeout=600) as response:
            for raw in response:
                line = raw.decode('utf-8').strip()
                if not line.startswith('data:'): continue
                value = line[5:].strip()
                if value == '[DONE]': done = True; break
                for choice in json.loads(value).get('choices', []):
                    if choice.get('finish_reason'): finish = choice['finish_reason']
                    for delta in (choice.get('delta') or {}).get('tool_calls') or []:
                        idx = delta['index']
                        call = calls.setdefault(idx, {'id': '', 'function': {'name': '', 'arguments': ''}})
                        if delta.get('id'): call['id'] += delta['id']
                        for key in ('name', 'arguments'):
                            if (delta.get('function') or {}).get(key): call['function'][key] += delta['function'][key]
        if not done: raise ValueError('missing stream [DONE]')
        tool_call_of({'choices': [{'message': {'tool_calls': list(calls.values())}, 'finish_reason': finish}]})
        return 'stream assembled to get_weather(city=Paris) with id and tool_calls finish'
    run_case('api_tool_stream', tool_stream)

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
            entries = [e for e in models.get('models', []) if e.get('id') == 'granite-diagnostic']
            if len(entries) != 1:
                emit('api_registry', 'FAIL', 'diagnostic model missing or duplicated in registry')
            elif entries[0].get('problem'):
                emit('api_registry', 'WARN', 'registry reports: ' + str(entries[0]['problem']))
            elif entries[0].get('status') != 'loaded' or not entries[0].get('current'):
                emit('api_registry', 'FAIL', 'diagnostic model not loaded/current: ' + json.dumps(entries[0])[:600])
            else:
                emit('api_registry', 'PASS', 'diagnostic model loaded and current without registry problem')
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
        advanced_checks()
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
        if any(status == 'FAIL' for _, status in RESULTS): sys.exit(1)
    except Exception as e:
        emit('api_setup', 'FAIL', str(e))
        sys.exit(1)
