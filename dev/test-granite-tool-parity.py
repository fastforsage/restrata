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
import shutil
import subprocess
import tempfile

source = pathlib.Path(sys.argv[1]).resolve()
root = pathlib.Path(__file__).resolve().parent.parent
temp = tempfile.TemporaryDirectory()
work = pathlib.Path(temp.name)
shutil.copytree(source / 'terminal/serve', work / 'terminal/serve')
(work / 'terminal/tools').mkdir(parents=True)
shutil.copy(source / 'terminal/tools/strata_tokenizer.py', work / 'terminal/tools/strata_tokenizer.py')
subprocess.run(['git', 'apply', str(root / 'poly-granite-tokenizer.patch')], cwd=work, check=True)
sys.path.insert(0, str(work / 'terminal'))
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

# Granite-only input behavior; other models retain upstream defaults.
request = {'messages': [{'role': 'user', 'content': 'hello'},
                        {'role': 'system', 'content': 'later instruction'},
                        {'role': 'user', 'content': 'again'}],
           'tools': [TOOL], 'chat_template_kwargs': {'documents': [{'doc_id': 1, 'text': 'reference'}]}}
messages, tools, kwargs = openai_to_messages(request, granite=True)
assert messages[1]['role'] == 'system'
assert kwargs['documents'] == request['chat_template_kwargs']['documents']
old_messages, _, old_kwargs = openai_to_messages(request)
assert old_messages[1]['role'] == 'user' and 'documents' not in old_kwargs
try:
    openai_to_messages({'messages': request['messages'], 'chat_template_kwargs': {'documents': 'bad'}}, granite=True)
except ValueError: pass
else: raise AssertionError('invalid documents accepted')
server = ast.parse((work / 'terminal/serve/server.py').read_text())
cls = next(x for x in server.body if isinstance(x, ast.ClassDef) and x.name == 'Service')
method = next(x for x in cls.body if isinstance(x, ast.FunctionDef) and x.name == '_read_tokenizer')
assignment = next(x for x in method.body if isinstance(x, ast.Assign) and
                  any(isinstance(t, ast.Attribute) and t.attr == 'openai_tools' for t in x.targets))
class Stub: pass
for granite, expected in [(True, True), (False, False)]:
    svc = Stub(); svc.call_format = 'function'; svc.granite_dbrx = granite
    exec(compile(ast.fix_missing_locations(ast.Module(body=[assignment], type_ignores=[])), '<server>', 'exec'),
         {'self': svc, 'pre': 'dbrx'})
    assert svc.openai_tools is expected
print('PASS Granite input: system roles, documents, OpenAI tool schemas; other models unchanged')
