#!/usr/bin/env python3
import importlib.util
import json
from pathlib import Path
root = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('accept', root / 'scripts/check-granite-acceptance.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
cli = '''A1 == A2: tokens and finish match. Diagnostic only
top-1 matches: 15/16
PREFIX PASS: ok
PASS context=256: ok
PASS context=1024: ok
PASS context=2048: ok
RETRIEVAL MATCH: ok
[russian] answer
[code] answer
SUMMARY cases=9 answer_contains_expected=9/9 continuation_equal=9/9 long_prefix_reused=9/9
'''
api = '\n'.join('ACCEPTANCE ' + json.dumps({'name': name, 'status': status, 'detail': 'example'})
                for name, status in [('api_health', 'PASS'), ('api_chat', 'FAIL'), ('ui_browser', 'SKIP')])
rows = m.evaluate(cli, api, 0, 0, True, {'samples': 10})
by_name = {r['test']: r for r in rows}
assert by_name['synthetic context 2048']['status'] == 'PASS'
assert by_name['A/B/A token state']['status'] == 'PASS'
assert {r['test']: r for r in m.evaluate('A1 == A2: mismatch', '', 1, 1, True, {})}['A/B/A token state']['status'] == 'SKIP'
assert by_name['varied long contexts']['status'] == 'PASS'
assert by_name['CPU/GPU 16-step comparison']['status'] == 'REVIEW'
assert by_name['api_chat']['status'] == 'FAIL'
assert by_name['ui_browser']['status'] == 'SKIP'
assert by_name['api_reload']['status'] == 'SKIP'
assert by_name['full logits / maximum context']['status'] == 'SKIP'
assert by_name['production service restored']['status'] == 'PASS'
assert by_name['production health restored']['status'] == 'SKIP'
health_rows = {r['test']: r for r in m.evaluate(cli, api, 0, 0, True, {}, health_before='http_200', health_after='unavailable')}
assert health_rows['production health restored']['status'] == 'FAIL'
health_rows = {r['test']: r for r in m.evaluate(cli, api, 0, 0, True, {}, health_before='http_200', health_after='http_200')}
assert health_rows['production health restored']['status'] == 'PASS'
failed = {r['test']: r for r in m.evaluate('', '', 1, 1, False, {})}
assert failed['CLI suite completion']['status'] == 'FAIL'
assert failed['varied long contexts']['status'] == 'SKIP'
assert failed['production service restored']['status'] == 'FAIL'
print('Granite acceptance evidence tests passed')
