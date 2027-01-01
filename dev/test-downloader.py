#!/usr/bin/env python3
# E2E-тест scripts/downloader.py: мини Range-файл-сервер + полный цикл (старт → прогресс →
# отмена с удалением .part → докачка → завершение → файл на диске; 507 при нехватке места;
# 409 без активной; 401 без ключа). Всё в одном процессе.
import hashlib
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.urandom(3 * 1024 * 1024)                      # 3 MiB fake gguf
BAD = os.urandom(2 * 1024 * 1024)                       # другой sha (для несовпадения)
FILE_SHA = hashlib.sha256(DATA).hexdigest()

FILE_PORT, DL_PORT = 8197, 8196


class FileHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        slow = self.path.endswith("slow.gguf")
        if self.path not in ("/test/repo/resolve/main/fake.gguf", "/test/repo/resolve/main/slow.gguf"):
            self.send_error(404)
            return
        blob = DATA if not slow or True else DATA
        m = re.match(r"bytes=(\d+)-", self.headers.get("Range") or "")
        start = int(m.group(1)) if m else 0
        part = blob[start:]
        self.send_response(206 if start else 200)
        self.send_header("Content-Type", "application/octet-stream")
        if start:
            self.send_header("Content-Range", f"bytes {start}-{len(blob)-1}/{len(blob)}")
        self.send_header("Content-Length", str(len(part)))
        self.end_headers()
        if slow:
            for i in range(0, len(part), 65536):
                self.wfile.write(part[i:i + 65536])
                self.wfile.flush()
                time.sleep(0.03)
        else:
            self.wfile.write(part)


class FileSrv(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def api(method, path, body=None, auth=True):
    req = urllib.request.Request(f"http://127.0.0.1:{DL_PORT}{path}", method=method)
    if auth:
        req.add_header("Authorization", "Bearer 1234")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data=data, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main():
    bad = 0
    tmp = tempfile.mkdtemp(prefix="dltest-")
    models = os.path.join(tmp, "models")
    os.makedirs(models)
    fs = FileSrv(("127.0.0.1", FILE_PORT), FileHandler)
    threading.Thread(target=fs.serve_forever, daemon=True).start()
    env = dict(os.environ, DOWNLOADER_PORT=str(DL_PORT), MODELS_DIR=models,
               STRATA_API_TOKEN="1234", HF_BASE=f"http://127.0.0.1:{FILE_PORT}",
               DOWNLOAD_STATE_PATH=os.path.join(tmp, "state.json"))
    dl = subprocess.Popen([sys.executable, os.path.join(REPO, "scripts", "downloader.py")],
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(40):
            try:
                api("GET", "/api/downloads")
                break
            except Exception:
                time.sleep(0.1)
        # Diagnostic endpoints require auth and cannot accept a command, path or arguments.
        assert api("GET", "/api/downloads/diagnostics", auth=False)[0] == 401
        assert api("GET", "/api/downloads/diagnostics/nemotron-cache", auth=False)[0] == 401
        assert isinstance(api("GET", "/api/downloads/diagnostics/nemotron-cache")[1]["available"], bool)
        assert api("POST", "/api/downloads/diagnostics", {"command":"id"})[0] == 400
        assert api("POST", "/api/downloads/diagnostics/cancel", {"path":"/tmp"})[0] == 400
        assert api("GET", "/api/downloads/diagnostics")[1]["state"] == "idle"
        print("✓ diagnostics require auth and reject user-selected commands")
        # Invalid or uninstalled projectors are rejected before downloads start.
        for candidate in ("../../bad", "inkling", "qwen36", "ornith-mini", "gemma4"):
            code, _ = api("POST", "/api/downloads", {"projector": candidate})
            if code != 400:
                raise AssertionError(f"unexpected projector response {candidate}: {code}")
        print("✓ mmproj requires a known, installed model")
        # 1) 401 без ключа
        code, _ = api("GET", "/api/downloads", auth=False)
        print("✓ 401 без ключа" if code == 401 else f"✗ ждали 401, получили {code}")
        bad += code != 401
        # 2) статус: пресеты + мета (README) + exists (файл ornith уже лежит) + диск
        open(os.path.join(models, "Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf"), "wb").close()
        code, d = api("GET", "/api/downloads")
        pres = d.get("presets", {})
        o, k = pres.get("ornith", {}), pres.get("kat", {})
        ok = (code == 200 and len(pres) == 15 and not d["busy"]
              and d.get("disk_free_gb", 0) > 0 and d.get("disk_total_gb", 0) > d["disk_free_gb"]
              and o.get("exists") is True and k.get("exists") is False
              and o.get("title") == "Ornith-1.5 APEX-MTP-I Quality" and o.get("quant") == "4–6 bit"
              and o.get("ctx") == 131072 and o.get("speed") is None and o.get("ru") is None
              and o.get("mtp") is True and o.get("purpose") == "universal"
              and k.get("title") == "KAT-Coder-V2.5-Dev APEX-MTP" and k.get("mtp") is True
              and k.get("purpose") == "coder-agent" and k.get("exists") is False
              and k.get("base") == "Qwen3.6-35B-A3B"
              and pres.get("tiel", {}).get("base") == "Ornith-1.5"
              and pres.get("gemma4", {}).get("mtp") is False
              and pres.get("gemma4", {}).get("base") == "Gemma426B-A4B"
              and pres.get("gemma4", {}).get("repo") == "andyjack/Huihui-gemma-4-26B-A4B-it-abliterated-GGUF"
              and pres.get("gemma4", {}).get("file") == "Huihui-gemma-4-26B-A4B-it-abliterated-Q4_K_M.gguf"
              and pres.get("medgemma2", {}).get("repo") == "ggml-org/medgemma-2-26B-A4B-it-GGUF"
              and pres.get("medgemma2", {}).get("file") == "medgemma-2-26B-A4B-it-Q6_K.gguf"
              and pres.get("medgemma2", {}).get("bytes") == 23172478016
              and pres.get("medgemma2", {}).get("sha256") == "5a524cf55b5e6af0c4536ce26bd8ba1963a71e8d3aa8e7fb96c4ffaef6d5d28f"
              and pres.get("medgemma2", {}).get("projector", {}).get("bytes") == 1194828000
              and pres.get("leanqwen", {}).get("projector", {}).get("bytes") == 902822144
              and pres.get("leanqwen", {}).get("projector", {}).get("experimental") is True
              and pres.get("pplx", {}).get("repo") == "perplexity-ai/pplx-computer-qwen-3-8-27b-dflash2-gguf-20260826"
              and pres.get("pplx", {}).get("file") == "qwen38-27b-Q4_K_M.gguf"
              and pres.get("pplx", {}).get("mtp") is None
              and pres.get("pplx", {}).get("purpose") == "universal"
              and pres.get("nemotron", {}).get("repo") == "ggml-org/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF"
              and pres.get("nemotron", {}).get("file") == "NVIDIA-Nemotron-3.5-Lightning-30B-A3B-Q4_0.gguf"
              and pres.get("nemotron", {}).get("bytes") == 18898091616
              and pres.get("nemotron", {}).get("sha256") == "b09a3de2c7459c63590e23f4ddc52670d12dc7c28fd834e71cb6c917423b133b"
              and pres.get("nemotron", {}).get("download_only") is False
              and pres.get("flint", {}).get("purpose") == "coder-agent"
              and pres.get("flint", {}).get("quant") == "Q4_K_M"
              and pres.get("flint", {}).get("repo") == "Xylolabs/flint-v1.1-GGUF"
              and pres.get("flint", {}).get("bytes") == 24166841600
              and pres.get("flint", {}).get("sha256") == "70450386fb01dc1e1ac857854b8e12b28ed416a41ace1fa476289a842e6dddfe"
              and pres.get("inkling", {}).get("file") == "Inkling-2-Mini-IQ4_NL.gguf"
              and pres.get("inkling-codingagent-q4", {}).get("download_only") is False
              and pres.get("inkling-codingagent-q4", {}).get("bytes") == 17629759456
              and pres.get("inkling-codingagent-q4", {}).get("sha256") == "b4ac7c6bd290354b46f5da20f18deab305b95d345f35b741463d6b85e60252ed"
              and not pres.get("granite4", {}).get("download_only")
              and pres.get("granite4", {}).get("bytes") == 19571977120
              and pres.get("qwopus", {}).get("mtp") is True
              and pres.get("leanqwen", {}).get("repo") == "headroomlabs/LeanQwen-35B-A3B-GGUF"
              and pres.get("leanqwen", {}).get("file") == "LeanQwen-35B-A3B-Q4_K_M.gguf"
              and pres.get("leanqwen", {}).get("bytes") == 36107027744
              and pres.get("leanqwen", {}).get("sha256") == "ff21b58a1aa1c375bbf9a564a4800023114d8d0b3728af99925a241ef9832ca4"
              and pres.get("leanqwen", {}).get("ru") is None)
        print("✓ статус: 15 пресетов + мета/base/exists, диск free/total" if ok
              else f"✗ статус: {code} {str(d)[:200]}")
        bad += not ok
        # 2b) проверка места ДО старта: заведомо непомещающийся файл → 507, слот не занят
        code, d = api("POST", "/api/downloads", {"repo": "test/repo", "file": "huge.gguf",
                                                 "bytes": 999_000_000_000})
        _, d2 = api("GET", "/api/downloads")
        ok = code == 507 and not d2.get("job")
        print("✓ мало места → 507, job не создан" if ok else f"✗ precheck: {code} {str(d)[:120]}")
        bad += not ok
        # 3) custom repo/file → файл скачивается (3 MiB, докачка не нужна)
        code, d = api("POST", "/api/downloads", {"repo": "test/repo", "file": "fake.gguf"})
        ok = code == 202 and d.get("job", {}).get("state") == "downloading"
        print("✓ старт: 202" if ok else f"✗ старт: {code} {str(d)[:150]}")
        bad += not ok
        state, j = "", None
        for _ in range(100):
            time.sleep(0.1)
            _, d = api("GET", "/api/downloads")
            j = d.get("job") or (d["history"][0] if d.get("history") else None)
            state = (j or {}).get("state")
            if state in ("finished", "error", "cancelled"):
                break
        dest = os.path.join(models, "fake.gguf")
        sha_ok = os.path.exists(dest) and hashlib.sha256(open(dest, "rb").read()).hexdigest() == FILE_SHA
        ok = state == "finished" and sha_ok
        print("✓ загрузка finished, sha256 совпал, файл на диске" if ok else f"✗ state={state}, file={os.path.exists(dest)}")
        bad += not ok
        # 4) второй POST во время простоя не должен занять слот навсегда — busy только при активной
        #    проверим busy: запускаем большой файл и тут же второй POST
        #    (файл-сервер отдаёт 3 MiB быстро, поэтому busy-тест через медленный сервер не нужен —
        #     проверяем только контракт 409 на отмену без активной загрузки)
        code, _ = api("POST", "/api/downloads/cancel")
        print("✓ cancel без активной → 409" if code == 409 else f"✗ cancel без активной: {code}")
        bad += code != 409
        # 5) пресет из каталога (используем fake-пресет? пресеты захардкожены на HF) —
        #    вместо этого повторная загрузка того же файла перезаписывает корректно
        os.remove(dest)
        code, _ = api("POST", "/api/downloads", {"repo": "test/repo", "file": "fake.gguf"})
        for _ in range(100):
            time.sleep(0.1)
            _, d = api("GET", "/api/downloads")
            j = d.get("job") or (d["history"][0] if d.get("history") else None)
            if (j or {}).get("state") in ("finished", "error", "cancelled"):
                break
        ok = (j or {}).get("state") == "finished" and os.path.exists(dest)
        print("✓ повторная загрузка finished" if ok else f"✗ повтор: {str(j)[:120]}")
        bad += not ok
        # 6) unknown preset → 400
        code, _ = api("POST", "/api/downloads", {"preset": "nope"})
        print("✓ неизвестный пресет → 400" if code == 400 else f"✗ unknown preset: {code}")
        bad += code != 400
        # 7) отмена → .part УДАЛЯЕТСЯ (приёмка спринта 29); докачка — через заранее созданный .part
        code, _ = api("POST", "/api/downloads", {"repo": "test/repo", "file": "slow.gguf",
                                                 "bytes": len(DATA)})
        ok = code == 202
        print("✓ slow-старт: 202" if ok else f"✗ slow-старт: {code}")
        bad += not ok
        time.sleep(0.8)                                # успеть скачать кусок
        code, d = api("POST", "/api/downloads/cancel")
        ok = code == 200
        print("✓ cancel активной: 200" if ok else f"✗ cancel активной: {code}")
        bad += not ok
        part = os.path.join(models, "slow.gguf.part")
        for _ in range(30):                            # поток успевает закрыть файл и удалить .part
            if not os.path.exists(part):
                break
            time.sleep(0.1)
        ok = not os.path.exists(part)
        print("✓ cancel: .part удалён" if ok else f"✗ .part остался: {os.path.exists(part)}")
        bad += not ok
        # докачка: кладём первый мегабайт сами — Range возьмёт остаток
        with open(part, "wb") as f:
            f.write(DATA[:1024 * 1024])
        code, _ = api("POST", "/api/downloads", {"repo": "test/repo", "file": "slow.gguf",
                                                 "bytes": len(DATA)})
        for _ in range(200):
            time.sleep(0.1)
            _, d = api("GET", "/api/downloads")
            j = d.get("job") or (d["history"][0] if d.get("history") else None)
            if (j or {}).get("state") in ("finished", "error", "cancelled"):
                break
        dest2 = os.path.join(models, "slow.gguf")
        sha_ok = os.path.exists(dest2) and hashlib.sha256(open(dest2, "rb").read()).hexdigest() == FILE_SHA
        ok = (j or {}).get("state") == "finished" and sha_ok
        print("✓ докачка finished, sha256 совпал" if ok else f"✗ resume: state={(j or {}).get('state')}, sha_ok={sha_ok}")
        bad += not ok
    finally:
        dl.terminate()
        try:
            dl.wait(timeout=5)
        except subprocess.TimeoutExpired:
            dl.kill()
        fs.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
    print("TEST OK" if bad == 0 else f"TEST FAIL ({bad})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
