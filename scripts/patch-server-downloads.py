#!/usr/bin/env python3
"""Врезка прокси /api/downloads* в serve/server.py (restrata, идемпотентно).

Запускается bootstrap-командой docker-compose.run.yml ДО os.execv:
сервер на :8085 отдаёт API качалки, сам downloader слушает только
127.0.0.1:8091 внутри контейнера — внешних портов не публикуется.

Поведение:
  * уже пропатчен (маркер def _proxy_downloads) → no-op, exit 0;
  * якоря не найдены (образ обновился) → предупреждение, exit 0,
    файл НЕ меняется — старт сервера не ломается, качалка просто
    станет недоступной (UI покажет локализованное сообщение);
  * иначе → три вставки, compile()-проверка, запись, exit 0.
"""
import sys
from pathlib import Path

MARKER = "def _proxy_downloads"

# do_GET: путь + уникальная ветка _foreign_page(body=False) — только в do_GET
GET_ANCHOR = (
    '        def do_GET(self):\n'
    '            path = self.path.split("?")[0].rstrip("/")\n'
    '            if path.startswith("/v1/") and self._foreign_page(body=False):'
)
GET_NEW = (
    '        def do_GET(self):\n'
    '            path = self.path.split("?")[0].rstrip("/")\n'
    '            if path.startswith("/api/downloads"):\n'
    '                if self._authorized():\n'
    '                    return self._proxy_downloads("GET")\n'
    '                return\n'
    '            if path.startswith("/v1/") and self._foreign_page(body=False):'
)

# _post: строка с комментарием — уникальна (в _json другой текст)
POST_ANCHOR = (
    '            path = V1_V1_ALIASES.get(path, path)         '
    '# an Anthropic client given ".../v1" as its base posts /v1/v1/messages'
)
POST_NEW = (
    POST_ANCHOR + '\n'
    '            if path.startswith("/api/downloads"):\n'
    '                return self._proxy_downloads("POST")'
)

# метод перед do_GET (def do_GET в файле один)
METHOD_ANCHOR = "        def do_GET(self):\n"
METHOD_BLOCK = '''        def _proxy_downloads(self, method: str) -> None:
            # restrata: прокси /api/downloads* -> локальный downloader (127.0.0.1:8091)
            body = None
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                body = self.rfile.read(n)
            req = urllib.request.Request("http://127.0.0.1:8091" + self.path, data=body, method=method)
            for k, v in self.headers.items():
                if k.lower() in ("host", "connection", "content-length", "transfer-encoding"):
                    continue
                req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    data = r.read()
                    code = r.status
                    ctype = r.headers.get("Content-Type") or "application/json"
            except Exception as e:
                code = getattr(e, "code", None)
                if code is None:
                    self._json(503, {"error": {"message": f"downloader: {e}"}})
                    return
                try:
                    data = e.read()
                except Exception:
                    data = b"{}"
                ctype = "application/json"
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

'''


def main(argv):
    if len(argv) < 2:
        print("[patch-server] usage: patch-server-downloads.py <server.py>", flush=True)
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"[patch-server] нет файла {path} — пропущено", flush=True)
        return 0
    text = path.read_text(encoding="utf-8")
    if MARKER in text:
        print("[patch-server] уже пропатчен — no-op", flush=True)
        return 0
    checks = [(GET_ANCHOR, "do_GET"), (POST_ANCHOR, "_post"), (METHOD_ANCHOR, "def do_GET")]
    missing = [name for anchor, name in checks if text.count(anchor) != 1]
    if missing:
        print(
            "[patch-server] якоря не найдены/не уникальны "
            f"({', '.join(missing)}) — образ обновился? прокси НЕ врезан",
            flush=True,
        )
        return 0
    new = text.replace(GET_ANCHOR, GET_NEW, 1).replace(POST_ANCHOR, POST_NEW, 1)
    new = new.replace(METHOD_ANCHOR, METHOD_BLOCK + METHOD_ANCHOR, 1)
    try:
        compile(new, str(path), "exec")
    except SyntaxError as e:
        print(f"[patch-server] синтаксис после врезки не сошёлся ({e}) — файл не изменён", flush=True)
        return 0
    path.write_text(new, encoding="utf-8")
    print("[patch-server] врезан прокси /api/downloads -> 127.0.0.1:8091", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
