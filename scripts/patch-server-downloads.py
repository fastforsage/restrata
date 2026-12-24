#!/usr/bin/env python3
"""Врезка в serve/server.py (restrata, идемпотентно, три независимых прохода).

Запускается bootstrap-командой docker-compose.run.yml ДО os.execv:
  1) прокси /api/downloads* → локальный downloader (127.0.0.1:8091);
  2) POST /api/models/delete — удаление модели (конфиг strata-*.json + .gguf);
  3) done-строка запроса → дубль в файл лога: сервер печатает
     "[strata] done: ... tok/s ... expert cache N% hit" только в stdout
     (docker logs), а панель/Benchmark читают /data/strata.log — без дубля
     done_count/hit% в panel-data.js всегда пустые.

Каждый проход со своим маркером: установлен после спринта 28 прокси уже
врезан — остальные проходы всё равно добавятся (и наоборот). Якоря не найдены
(образ обновился) → предупреждение, файл не меняется — старт сервера не
ломается, функция просто будет недоступна (UI покажет сообщение).
"""
import sys
from pathlib import Path

PROXY_MARKER = "def _proxy_downloads"
DELETE_MARKER = "def _restrata_delete_model"
DONE_MARKER = "_restrata: done → и в файл лога"

# ---------- проход 1: прокси скачивания ----------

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
OLD_POST_ROUTE = (
    '            if path.startswith("/api/downloads"):\n'
    '                return self._proxy_downloads("POST")'
)
NEW_POST_ROUTE = (
    '            if path.startswith("/api/downloads"):\n'
    '                if path.startswith("/api/downloads/diagnostics") and not self._own_page("GPU diagnostics can run"):\n'
    '                    return\n'
    '                return self._proxy_downloads("POST")'
)
POST_NEW = POST_ANCHOR + '\n' + NEW_POST_ROUTE

OLD_PROXY_BODY = (
    '            body = None\n'
    '            n = int(self.headers.get("Content-Length") or 0)\n'
    '            if n:\n'
    '                body = self.rfile.read(n)\n'
)
NEW_PROXY_BODY = (
    '            # _body marks the request consumed, preventing the HTTP/1.1\n'
    '            # post-response drain from eating the next request.\n'
    '            body = self._body() if method == "POST" else None\n'
)

# метод перед do_GET (def do_GET в файле один)
METHOD_ANCHOR = "        def do_GET(self):\n"
PROXY_BLOCK = '''        def _proxy_downloads(self, method: str) -> None:
            # restrata: прокси /api/downloads* -> локальный downloader (127.0.0.1:8091)
            # _body marks the request consumed, preventing the HTTP/1.1
            # post-response drain from eating the next request.
            body = self._body() if method == "POST" else None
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

# ---------- проход 2: удаление модели ----------

# маршрут в _post: якорь — существующая ветка load/unload (уникальна)
ROUTE_ANCHOR = (
    '            if path in ("/api/models/load", "/api/models/unload"):\n'
    '                self._models_post(path)\n'
    '                return'
)
ROUTE_NEW = (
    ROUTE_ANCHOR + '\n'
    '            if path == "/api/models/delete":\n'
    '                return self._restrata_delete_model()'
)

DELETE_BLOCK = '''        def _restrata_delete_model(self):
            # restrata: удаление модели — конфиг strata-*.json + её .gguf; текущую нельзя
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if not 0 <= length <= 65536:
                self._json(400, {"error": {"message": "send a JSON object of at most 64 KiB"}})
                return
            raw = self.rfile.read(length) if length else b""
            if not self._own_page("the model can be deleted"):
                return
            try:
                req = json.loads(raw or b"{}")
                if not isinstance(req, dict):
                    raise ValueError
            except ValueError:
                self._json(400, {"error": {"message": "send a JSON object"}})
                return
            name = req.get("model")
            if not isinstance(name, str) or not name.strip():
                self._json(400, {"error": {"message": 'send {"model": "<name>"}; GET /api/models lists the names'}})
                return
            models = svc.models()               # models() — метод Service, у Handler к нему через svc
            low = name.strip().lower()
            # только точное имя (в отличие от find()): удаление не должно угадывать по подстроке
            target = next((e for e in models if low in (e["id"].lower(),
                                                        Path(e["config"]).name.lower(),
                                                        Path(e["config"]).stem.lower())), None)
            if target is None:
                self._json(404, {"error": {"message": f"no model named {name!r}",
                                           "models": [e["id"] for e in models]}})
                return
            if target.get("current"):
                self._json(409, {"error": {"message": "this model is current — switch to another one first"}})
                return
            if target.get("status") == "loading":
                self._json(409, {"error": {"message": "the model is loading — wait for it"}})
                return
            p = target.get("path")
            if p and Path(str(p) + ".part").exists():
                self._json(409, {"error": {"message": "this model's file is being downloaded — cancel it first"}})
                return
            shared = bool(p) and any(e is not target and e.get("path") == p for e in models)
            out = {"id": target["id"], "config_removed": False, "file_removed": False, "file_shared": shared}
            try:
                Path(target["config"]).unlink()
                out["config_removed"] = True
            except OSError as e:
                self._json(500, {"error": {"message": f"config: {e}"}})
                return
            if p and not shared:
                try:
                    Path(p).unlink()
                    out["file_removed"] = True
                except FileNotFoundError:
                    out["file_removed"] = False          # файла уже нет — конфиг убран
                except OSError as e:
                    out["file_error"] = str(e)
            self._json(200, out)

'''


# ---------- проход 3: done-строка → и в файл лога ----------
# Якорь — точные две строки print из server.py @42e489d (закреплённый коммит
# POLYSTRATA, cat -A проверен):28 пробелов у print, 34 у продолжения.
DONE_ANCHOR = (
    '                            print(f"[strata] done: {n} tokens in {el:.0f} s ({rate_txt}) "\n'
    '                                  f"({finish}, cancel={cancel.is_set()}){hit_msg}", flush=True)\n'
)
DONE_NEW = (
    '                            # _restrata: done → и в файл лога (панель/Benchmark)\n'
    '                            try:\n'
    '                                with open(os.environ.get("STRATA_LOG") or "/data/strata.log", "a", encoding="utf-8") as _rh:\n'
    '                                    _rh.write(f"[strata] done: {n} tokens in {el:.0f} s ({rate_txt}) "\n'
    '                                              f"({finish}, cancel={cancel.is_set()}){hit_msg}\\n")\n'
    '                            except OSError as _re:\n'
    '                                print(f"[restrata] cannot write done to STRATA_LOG: {_re}", flush=True)\n'
    + DONE_ANCHOR
)


def patch_text(text):
    """(новый текст, был_ли_изменен, список заметок) — каждый проход независим."""
    notes = []
    changed = False

    if PROXY_MARKER in text:
        upgraded = False
        if text.count(OLD_PROXY_BODY) == 1:
            text = text.replace(OLD_PROXY_BODY, NEW_PROXY_BODY, 1)
            upgraded = True
        if text.count(OLD_POST_ROUTE) == 1:
            text = text.replace(OLD_POST_ROUTE, NEW_POST_ROUTE, 1)
            upgraded = True
        if upgraded:
            changed = True
            notes.append("proxy: исправлены чтение тела и проверка источника диагностики")
        else:
            notes.append("proxy: уже пропатчен — no-op")
    else:
        missing = [n for a, n in ((GET_ANCHOR, "do_GET"), (POST_ANCHOR, "_post"),
                                  (METHOD_ANCHOR, "def do_GET")) if text.count(a) != 1]
        if missing:
            notes.append(f"proxy: якоря не найдены/не уникальны ({', '.join(missing)}) — НЕ врезано")
        else:
            text = text.replace(GET_ANCHOR, GET_NEW, 1).replace(POST_ANCHOR, POST_NEW, 1)
            text = text.replace(METHOD_ANCHOR, PROXY_BLOCK + METHOD_ANCHOR, 1)
            changed = True
            notes.append("proxy: врезан прокси /api/downloads -> 127.0.0.1:8091")

    if DELETE_MARKER in text:
        notes.append("delete: уже пропатчен — no-op")
    else:
        missing = [n for a, n in ((ROUTE_ANCHOR, "_post route"), (METHOD_ANCHOR, "def do_GET"))
                   if text.count(a) != 1]
        if missing:
            notes.append(f"delete: якоря не найдены/не уникальны ({', '.join(missing)}) — НЕ врезано")
        else:
            text = text.replace(ROUTE_ANCHOR, ROUTE_NEW, 1)
            text = text.replace(METHOD_ANCHOR, DELETE_BLOCK + METHOD_ANCHOR, 1)
            changed = True
            notes.append("delete: врезан POST /api/models/delete")

    if DONE_MARKER in text:
        notes.append("done→log: уже пропатчен — no-op")
    else:
        if text.count(DONE_ANCHOR) != 1:
            notes.append("done→log: якорь не найден/не уникален — НЕ врезано")
        else:
            text = text.replace(DONE_ANCHOR, DONE_NEW, 1)
            changed = True
            notes.append("done→log: done-строка дублируется в файл лога (панель/Benchmark)")

    return text, changed, notes


def main(argv):
    if len(argv) < 2:
        print("[patch-server] usage: patch-server-downloads.py <server.py>", flush=True)
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"[patch-server] нет файла {path} — пропущено", flush=True)
        return 0
    text = path.read_text(encoding="utf-8")
    new, changed, notes = patch_text(text)
    for n in notes:
        print(f"[patch-server] {n}", flush=True)
    if not changed:
        return 0
    try:
        compile(new, str(path), "exec")
    except SyntaxError as e:
        print(f"[patch-server] синтаксис после врезки не сошёлся ({e}) — файл не изменён", flush=True)
        return 0
    path.write_text(new, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
