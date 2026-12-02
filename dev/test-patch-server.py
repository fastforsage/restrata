#!/usr/bin/env python3
"""Тест scripts/patch-server-downloads.py: врезка прокси /api/downloads в server.py.

Фикстура — точные якорные фрагменты реального serve/server.py (do_GET,
_post, V1_V1_ALIASES). Проверки:
  1) после запуска: маркер, GET/POST-ветки, compile() сходится;
  2) повторный запуск — no-op (файл байт-в-байт);
  3) якоря не найдены — файл не меняется, exit 0 (старт не ломаем).
"""
import pathlib
import py_compile
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parent.parent
PATCH = REPO / "scripts" / "patch-server-downloads.py"

# точные якоря реального server.py (проверено cat -A на /tmp/server.py):
# def-строки — 8 пробелов, тело — 12 (вложенный класс в файле образа)
FIXTURE = '''import urllib.request

V1_V1_ALIASES = {"/v1/messages": "/v1/messages", "/v1/chat/completions": "/v1/chat/completions"}

class Service:
    class Handler:
        def _json(self, code, obj, headers=None, retry_after=None):
            pass

        def _authorized(self):
            return True

        def _foreign_page(self, body=True):
            return False

        def do_OPTIONS(self):
            path = self.path.split("?")[0].rstrip("/")
            if path.startswith("/v1/"):
                pass

        def do_GET(self):
            path = self.path.split("?")[0].rstrip("/")
            if path.startswith("/v1/") and self._foreign_page(body=False):
                return
            if path == "/settings":
                self._json(200, {})

        def _post(self):
            if not self._authorized():
                return
            path = self.path.split("?")[0].rstrip("/")         # noqa: whitespace
            path = V1_V1_ALIASES.get(path, path)         # an Anthropic client given ".../v1" as its base posts /v1/v1/messages
            if path == "/settings":
                self._json(200, {})

        def do_POST(self):
            self._post()
'''

MARKER = "def _proxy_downloads"
GET_MARK = 'if path.startswith("/api/downloads"):'
POST_MARK = 'return self._proxy_downloads("POST")'


def run(patch_args):
    return subprocess.run([sys.executable, str(PATCH)] + patch_args,
                          capture_output=True, text=True)


def main():
    bad = 0
    py_compile.doraise = True
    try:
        py_compile.compile(str(PATCH), doraise=True)
        print("✓ patch скрипт py_compile")
    except py_compile.PyCompileError as e:
        print(f"✗ py_compile: {e}"); bad += 1

    with tempfile.TemporaryDirectory() as td:
        srv = pathlib.Path(td) / "server.py"
        srv.write_text(FIXTURE, encoding="utf-8")
        before = srv.read_bytes()

        r = run([str(srv)])
        ok1 = (r.returncode == 0 and MARKER in srv.read_text(encoding="utf-8")
               and GET_MARK in srv.read_text(encoding="utf-8")
               and POST_MARK in srv.read_text(encoding="utf-8"))
        print("✓ врезка: маркер + GET/POST-ветки" if ok1 else f"✗ врезка: {r.stdout!r} {r.stderr!r}")
        if not ok1: bad += 1
        after = srv.read_bytes()
        try:
            compile(after.decode("utf-8"), str(srv), "exec")
            print("✓ пропатченный файл компилируется")
        except SyntaxError as e:
            print(f"✗ синтаксис: {e}"); bad += 1

        r2 = run([str(srv)])
        ok2 = r2.returncode == 0 and srv.read_bytes() == after and "no-op" in r2.stdout
        print("✓ повторный запуск — no-op" if ok2 else f"✗ идемпотентность: {r2.stdout!r}")
        if not ok2: bad += 1

        srv2 = pathlib.Path(td) / "other.py"
        srv2.write_text("print('no anchors here')\n", encoding="utf-8")
        b2 = srv2.read_bytes()
        r3 = run([str(srv2)])
        ok3 = r3.returncode == 0 and srv2.read_bytes() == b2 and "НЕ врезан" in r3.stdout
        print("✓ якоря нет → файл не тронут, exit 0" if ok3 else f"✗ fallback: {r3.stdout!r}")
        if not ok3: bad += 1

    print("SERVER-PATCH OK" if bad == 0 else f"SERVER-PATCH FAIL ({bad})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
