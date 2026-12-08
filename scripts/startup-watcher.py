#!/workspace/.venv/bin/python -u
"""Печатает в лог, за сколько секунд сервер PolyStrata стал готов.

Бутстрап (entrypoint.sh / compose command) запускает этот файл перед
os.execv(server.py) и дальше не существует сам — а наблюдатель живёт
отдельным процессом, опрашивает /health и при status=ok && loaded=true
печатает итоговую строку:

    [restrata] старт: сервер готов за 42.3 с

RESTRATA_START_AT — time.time() в момент старта бутстрапа, чтобы в время
вошли токенизатор, патчи, качалка и загрузка весов, а не только server.py.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

PORT = int(os.environ.get("STRATA_PORT") or "8085")
T0 = float(os.environ.get("RESTRATA_START_AT") or time.time())
DEADLINE = T0 + 1800  # 30 минут: дольше ждать бессмысленно


def ready() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=3) as resp:
            if resp.status != 200:
                return False
            data = json.load(resp)
            return data.get("status") == "ok" and bool(data.get("loaded"))
    except Exception:
        return False


while time.time() < DEADLINE:
    if ready():
        print(f"[restrata] старт: сервер готов за {time.time() - T0:.1f} с", flush=True)
        sys.exit(0)
    time.sleep(0.5)

print(f"[restrata] старт: сервер не готов за {time.time() - T0:.0f} с (лимит 30 мин)", flush=True)
