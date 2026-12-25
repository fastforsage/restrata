#!/usr/bin/env python3
"""HTTP keep-alive regression using the actual proxy block, fake GPU worker.

The front-end replicates PolyStrata's body-read / post-response drain contract;
no GPU, real model, or downloaded data is touched.
"""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import sys
import textwrap
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import downloader

spec = importlib.util.spec_from_file_location('patch', ROOT/'scripts/patch-server-downloads.py')
patch = importlib.util.module_from_spec(spec); spec.loader.exec_module(patch)


class FakeJobs:
    def __init__(self): self.running = False
    def start(self): self.running = True; return True
    def stop(self): self.running = False; return True
    def snapshot(self): return {'state': 'running' if self.running else 'finished', 'log': 'test log', 'results': []}


downloader.DIAGNOSTICS = FakeJobs()
backend = ThreadingHTTPServer(('127.0.0.1', 0), downloader.Handler)
threading.Thread(target=backend.serve_forever, daemon=True).start()


def front(block):
    code = textwrap.dedent(block).replace('127.0.0.1:8091', '127.0.0.1:' + str(backend.server_port))
    ns = {'urllib': __import__('urllib.request', fromlist=['request'])}
    # import urllib.request from the same global name used by the patch
    import urllib.request
    ns['urllib'] = urllib
    exec(code, ns)
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = 3
        _proxy_downloads = ns['_proxy_downloads']
        def log_message(self, *a): pass
        def handle_one_request(self):
            self.body_read = False
            try: super().handle_one_request()
            finally:
                # Same relevant contract as the pinned server: anything that
                # hasn't called _body is drained after the reply.
                remaining = int(self.headers.get('Content-Length', 0)) if hasattr(self, 'headers') and not self.body_read else 0
                if remaining:
                    try: self.rfile.read1(remaining)
                    except OSError: self.close_connection = True
        def _body(self):
            self.body_read = True
            return self.rfile.read(int(self.headers.get('Content-Length', 0)))
        def _json(self, code, obj):
            data = json.dumps(obj).encode(); self.send_response(code)
            self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
        def do_POST(self): self._proxy_downloads('POST')
        def do_GET(self): self._proxy_downloads('GET')
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def sequence(server, body):
    c = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=4)
    headers = {'Authorization': 'Bearer 1234', 'Content-Type': 'application/json'}
    try:
        c.request('POST', '/api/downloads/diagnostics', body=body, headers=headers)
        r = c.getresponse(); assert r.status == 200; r.read()
        c.request('GET', '/api/downloads/diagnostics', headers=headers)
        r = c.getresponse(); status = r.status; payload = r.read()
        return status, payload
    finally: c.close()

try:
    old = front(patch.PROXY_BLOCK.replace(patch.NEW_PROXY_BODY, patch.OLD_PROXY_BODY))
    try:
        status, payload = sequence(old, '{}')
        assert status == 501 and b"Unsupported method ('T')" in payload, (status, payload)
    finally: old.shutdown(); old.server_close()
    fixed = front(patch.PROXY_BLOCK)
    try:
        for body in ('{}', None):
            status, payload = sequence(fixed, body)
            assert status == 200 and json.loads(payload)['log'] == 'test log', (status, payload)
    finally: fixed.shutdown(); fixed.server_close()
finally:
    backend.shutdown(); backend.server_close()
print('HTTP/1.1 regression: old proxy reproduces 501, fixed proxy preserves next request; fake GPU worker')
