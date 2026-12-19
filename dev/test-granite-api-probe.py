#!/usr/bin/env python3
"""Offline API probe and result collection; no Docker or model."""
import importlib.util
import io
import json
import pathlib
from unittest.mock import patch

root = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('probe', root / 'scripts/granite-api-probe.py')
p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p)
call = {'id': 'call-1', 'type': 'function', 'function': {'name': 'get_weather', 'arguments': '{"city":"Paris"}'}}
def mock_http(path, data=None):
    assert path == '/v1/chat/completions'
    if data.get('chat_template_kwargs'): msg = {'content': 'ZEPHYR-8162'}; finish = 'stop'
    elif any(m.get('role') == 'tool' for m in data['messages']): msg = {'content': 'sunny'}; finish = 'stop'
    elif data.get('tools'): msg = {'tool_calls': [call], 'content': None}; finish = 'tool_calls'
    else: msg = {'content': 'TANGERINE'}; finish = 'stop'
    return json.dumps({'choices': [{'message': msg, 'finish_reason': finish}]}).encode()
class MockResponse(io.BytesIO):
    pass
def mock_open(req, timeout):
    d = json.loads(req.data)
    if d.get('tools'):
        chunks = [{'choices': [{'delta': {'tool_calls': [{'index': 0, **call}]}, 'finish_reason': None}]},
                  {'choices': [{'delta': {}, 'finish_reason': 'tool_calls'}]}]
    else: chunks = [{'choices': [{'delta': {'content': 'Hello!'}, 'finish_reason': None}]}]
    return MockResponse((''.join('data: ' + json.dumps(c) + '\n\n' for c in chunks) + 'data: [DONE]\n\n').encode())
with patch.object(p, 'http', side_effect=mock_http), patch.object(p.urllib.request, 'urlopen', side_effect=mock_open):
    p.advanced_checks()
assert len(p.RESULTS) == 6 and all(status == 'PASS' for _, status in p.RESULTS), p.RESULTS
bad = {'choices': [{'message': {'content': 'raw text'}, 'finish_reason': 'stop'}]}
try: p.tool_call_of(bad)
except ValueError: pass
else: raise AssertionError('missing tool call accepted')
print('Granite API probe offline tests passed')
