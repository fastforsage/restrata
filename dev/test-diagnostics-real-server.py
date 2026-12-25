#!/usr/bin/env python3
"""Patched pinned PolyStrata HTTP server + downloader fake worker, no GPU/model."""
import http.client
from http.server import ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading

if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] != '--old'):
    raise SystemExit('usage: test-diagnostics-real-server.py <PolyStrata checkout> [--old]')
old = len(sys.argv) == 3
root = Path(__file__).resolve().parents[1]
source = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root/'scripts'))
import downloader

class FakeJobs:
    def __init__(self): self.started = 0
    def start(self): self.started += 1; return True
    def stop(self): return True
    def snapshot(self): return {'state':'running', 'log':'real server test', 'results':[]}

jobs = FakeJobs(); downloader.DIAGNOSTICS = jobs
backend = ThreadingHTTPServer(('127.0.0.1', 0), downloader.Handler)
threading.Thread(target=backend.serve_forever, daemon=True).start()
try:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        for name in ('serve', 'tools', 'strata_control', 'strata_cli'):
            shutil.copytree(source/'terminal'/name, tmp/'terminal'/name)
        spec = importlib.util.spec_from_file_location('restrata_patch', root/'scripts/patch-server-downloads.py')
        patch = importlib.util.module_from_spec(spec); spec.loader.exec_module(patch)
        path = tmp/'terminal/serve/server.py'
        text, changed, notes = patch.patch_text(path.read_text())
        assert changed and patch.NEW_PROXY_BODY in text and patch.NEW_POST_ROUTE in text, notes
        if old:
            text = text.replace(patch.NEW_PROXY_BODY, patch.OLD_PROXY_BODY, 1)
        text = text.replace('127.0.0.1:8091', '127.0.0.1:' + str(backend.server_port))
        path.write_text(text)
        sys.path[:0] = [str(tmp/'terminal'), str(tmp/'terminal/tools')]
        from serve.frontend import ChatTemplate
        from serve.server import ByteTokenizer, MockEngine, Service, serve
        tok = ByteTokenizer()
        svc = Service(MockEngine(tok, 'hello', max_context=4096), tok,
                      ChatTemplate(tmp/'terminal/serve/chat_template.jinja'))
        svc.api_key = '1234'
        server = serve(svc, port=0)
        def exchange(origin=None, body='{}'):
            c = http.client.HTTPConnection('127.0.0.1', server.server_address[1], timeout=8)
            headers = {'Authorization':'Bearer 1234', 'Content-Type':'application/json'}
            if origin: headers['Origin'] = origin
            try:
                c.request('POST','/api/downloads/diagnostics',body=body,headers=headers)
                r = c.getresponse(); status=r.status; data=r.read()
                if status != 200: return status, data, None
                c.request('GET','/api/downloads/diagnostics',headers={'Authorization':'Bearer 1234'})
                r = c.getresponse(); return status, data, (r.status, r.read())
            finally: c.close()
        try:
            for body in ('{}', None):
                status, data, get = exchange(body=body)
                if old and body == '{}':
                    assert status == 200 and get[0] == 501 and b"Unsupported method ('T')" in get[1], (status, data, get)
                else:
                    assert status == 200 and get[0] == 200 and json.loads(get[1])['log'] == 'real server test', (status, data, get)
            before = jobs.started
            status, _, _ = exchange(origin='https://foreign.invalid')
            assert status == 403 and jobs.started == before, status
        finally:
            server.shutdown(); server.server_close()
finally:
    backend.shutdown(); backend.server_close()
print('Pinned PolyStrata HTTP server + downloader:', 'old 501 reproduced' if old else 'fixed keep-alive OK', '; foreign-origin rejection OK; no GPU')
