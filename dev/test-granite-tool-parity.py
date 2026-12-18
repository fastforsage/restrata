#!/usr/bin/env python3
"""Offline Granite 4 tool-path characterization; no model, GPU, or vLLM install.

Uses the pinned PolyStrata frontend. Expectations for JSON tool calls follow
vLLM's Granite4ToolParser; input-path deviations are explicitly reported as
known gaps, not claimed as compatibility. Requires jinja2.
"""
import ast
import json
import pathlib
import sys

source = pathlib.Path(sys.argv[1]).resolve()
sys.path.insert(0, str(source / 'terminal'))
from serve.frontend import JsonOutputParser, openai_to_messages

TOOL = {'type': 'function', 'function': {'name': 'find_bbox', 'description': 'Find bounds',
        'parameters': {'type': 'object', 'properties': {'coordinates': {'type': 'array'}}}}}
OTHER = {'type': 'function', 'function': {'name': 'get_stock_price', 'parameters': {'type': 'object'}}}
args = {'coordinates': [[23.54, 43.1], [-12.2, 54.3]], 'label': 'Казань 🐈'}
calls = [{'name': 'find_bbox', 'arguments': args},
         {'name': 'get_stock_price', 'arguments': {'symbol': 'AAPL'}},
         {'name': 'find_bbox', 'arguments': json.dumps(args, ensure_ascii=False)}]
segments = ['Before ', ' between one ', ' between two ', ' after']
text = segments[0] + ''.join('<tool_call>' + json.dumps(c, ensure_ascii=False) + '</tool_call>' + segments[i+1]
                             for i, c in enumerate(calls))

# vLLM's public tests exercise string/object arguments, multiple calls, and chunks;
# compare semantic arguments, not JSON byte formatting or generated call IDs.
for size in (1, 2, 7, 20, len(text)):
    parser = JsonOutputParser(thinking=False, tools=[TOOL['function'], OTHER['function']],
                              stream_tools=True, declared_only=True)
    events = []
    for i in range(0, len(text), size):
        events.extend(parser.feed(text[i:i+size]))
    events.extend(parser.finish('stop'))
    content = ''.join(e.text or '' for e in events if e.kind == 'content')
    parsed = [(e.call.name, e.call.arguments) for e in events if e.kind == 'tool_call']
    assert content == ''.join(segments), (size, content)
    assert parsed == [('find_bbox', args), ('get_stock_price', {'symbol': 'AAPL'}),
                      ('find_bbox', args)], (size, parsed)
print('PASS parser: three calls, string/object arguments, Unicode, content, 5 chunk sizes')

# Invalid or incomplete tags should not become executable tool calls.
for text in ('<tool_call>{broken}</tool_call>', '<tool_call>{"name":"find_bbox","arguments":{}}'):
    p = JsonOutputParser(thinking=False, tools=[TOOL['function']], declared_only=True)
    events = p.feed(text) + p.finish('stop')
    assert not any(e.kind == 'tool_call' for e in events), events
    assert ''.join(e.text or '' for e in events if e.kind == 'content') == text, events
print('PASS parser: malformed and incomplete calls remain text')

# The following are current pinned implementation behavior, NOT desired parity.
# These checks make the distinction visible until model-scoped fixes are tested.
request = {'messages': [{'role': 'user', 'content': 'hello'},
                        {'role': 'system', 'content': 'later instruction'},
                        {'role': 'user', 'content': 'again'}],
           'tools': [TOOL], 'chat_template_kwargs': {'documents': [{'doc_id': 1, 'text': 'reference'}]}}
messages, tools, kwargs = openai_to_messages(request)
if messages[1]['role'] != 'system':
    print('GAP input: a later system role is rewritten as user before rendering')
else:
    print('PASS input: later system role retained')
if 'documents' not in kwargs:
    print('GAP input: chat_template_kwargs.documents is discarded')
else:
    print('PASS input: documents reach template kwargs')

# Service.render_prompt can re-wrap tools only if _read_tokenizer sets openai_tools.
server = ast.parse((source / 'terminal/serve/server.py').read_text())
cls = next(x for x in server.body if isinstance(x, ast.ClassDef) and x.name == 'Service')
method = next(x for x in cls.body if isinstance(x, ast.FunctionDef) and x.name == '_read_tokenizer')
assignment = next(x for x in method.body if isinstance(x, ast.Assign) and
                  any(isinstance(t, ast.Attribute) and t.attr == 'openai_tools' for t in x.targets))
class Stub: pass
svc = Stub(); svc.call_format = 'function'; svc.granite_dbrx = True
scope = {'self': svc, 'pre': 'dbrx'}
exec(compile(ast.fix_missing_locations(ast.Module(body=[assignment], type_ignores=[])), '<server>', 'exec'), scope)
if not svc.openai_tools:
    print('GAP input: Granite tool definitions remain unwrapped (actual GGUF template requirements unverified)')
else:
    print('PASS input: Granite OpenAI tool definitions re-wrapped')
