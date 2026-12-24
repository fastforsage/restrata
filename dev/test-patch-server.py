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

        def _models_post(self, path):
            pass

        def _run(self):
            if 1:
                if 1:
                    if 1:
                        if 1:
                            print(f"[strata] done: {n} tokens in {el:.0f} s ({rate_txt}) "
                                  f"({finish}, cancel={cancel.is_set()}){hit_msg}", flush=True)

        def _post(self):
            if not self._authorized():
                return
            path = self.path.split("?")[0].rstrip("/")         # noqa: whitespace
            path = V1_V1_ALIASES.get(path, path)         # an Anthropic client given ".../v1" as its base posts /v1/v1/messages
            if path == "/settings":
                self._json(200, {})
            if path in ("/api/models/load", "/api/models/unload"):
                self._models_post(path)
                return

        def do_POST(self):
            self._post()
'''

MARKER = "def _proxy_downloads"
GET_MARK = 'if path.startswith("/api/downloads"):'
POST_MARK = 'return self._proxy_downloads("POST")'
DEL_MARKER = "def _restrata_delete_model"
DEL_ROUTE = 'if path == "/api/models/delete":'
DONE_MARK = "_restrata: done → и в файл лога"
# те же две строки, что в FIXTURE (синхронизация — assert ниже)
DONE_FIX = ('            if 1:\n'
            '                if 1:\n'
            '                    if 1:\n'
            '                        if 1:\n'
            '                            print(f"[strata] done: {n} tokens in {el:.0f} s ({rate_txt}) "\n'
            '                                  f"({finish}, cancel={cancel.is_set()}){hit_msg}", flush=True)\n')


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
        txt = srv.read_text(encoding="utf-8")
        ok1 = (r.returncode == 0 and MARKER in txt and GET_MARK in txt and POST_MARK in txt
               and DEL_MARKER in txt and DEL_ROUTE in txt and DONE_MARK in txt)
        print("✓ врезка: прокси (GET/POST) + delete-маршрут + done→log" if ok1 else f"✗ врезка: {r.stdout!r} {r.stderr!r}")
        if not ok1: bad += 1
        after = srv.read_bytes()
        try:
            compile(after.decode("utf-8"), str(srv), "exec")
            print("✓ пропатченный файл компилируется")
        except SyntaxError as e:
            print(f"✗ синтаксис: {e}"); bad += 1

        r2 = run([str(srv)])
        ok2 = (r2.returncode == 0 and srv.read_bytes() == after
               and r2.stdout.count("no-op") == 3)
        print("✓ повторный запуск — no-op ×3 (все прохода)" if ok2 else f"✗ идемпотентность: {r2.stdout!r}")
        if not ok2: bad += 1

        # Migration of the previously deployed proxy: consume through _body()
        # and enforce same-origin on diagnostics, once only.
        import importlib.util
        spec = importlib.util.spec_from_file_location('patch_server', PATCH)
        patch = importlib.util.module_from_spec(spec); spec.loader.exec_module(patch)
        old_proxy = txt.replace(patch.NEW_PROXY_BODY, patch.OLD_PROXY_BODY, 1).replace(patch.NEW_POST_ROUTE, patch.OLD_POST_ROUTE, 1)
        upgraded, changed, _ = patch.patch_text(old_proxy)
        again, changed_again, _ = patch.patch_text(upgraded)
        if not changed or changed_again or upgraded != again or patch.NEW_PROXY_BODY not in upgraded or patch.NEW_POST_ROUTE not in upgraded:
            print("✗ proxy migration"); bad += 1
        else:
            print("✓ legacy proxy upgraded once; body lifecycle and origin guard installed")

        # независимость проходов: delete-якоря И done-якоря нет → прокси врезается, оба пропускаются, exit 0
        assert DONE_FIX in FIXTURE, "DONE_FIX разошёлся с FIXTURE — поправьте константу"
        srv3 = pathlib.Path(td) / "half.py"
        srv3.write_text(FIXTURE.replace(
            '            if path in ("/api/models/load", "/api/models/unload"):\n'
            '                self._models_post(path)\n'
            '                return\n', "").replace(DONE_FIX, "            pass\n"), encoding="utf-8")
        r4 = run([str(srv3)])
        txt3 = srv3.read_text(encoding="utf-8")
        ok4 = (r4.returncode == 0 and MARKER in txt3 and DEL_MARKER not in txt3
               and DONE_MARK not in txt3
               and "delete" in r4.stdout and "НЕ врезано" in r4.stdout
               and "done→log" in r4.stdout)
        print("✓ нет delete-/done-якорей → только proxy врезан, два пропущены" if ok4 else f"✗ независимость: {r4.stdout!r}")
        if not ok4: bad += 1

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
