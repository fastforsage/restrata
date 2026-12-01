#!/usr/bin/env python3
"""Демо-бэкенд restrata для проверки клиентов API и панели без запущенного сервера.

Форматы ответов повторяют нативные эндпоинты PolyStrata (по исходникам serve/):
  /health, /metrics (live/engine/hardware/hardware_static/requests),
  /v1/status, /api/requests (+?id=), /api/expert-heat, /api/models,
  POST /v1/images/generations, /api/models/load|unload.

Запуск:  python3 dev/demo-restrata.py          # :8088 (env DEMO_PORT)
Превью панели «Система» (web-native/):
  STRATA_PANEL_JSON=./web-native/panel-data.js STRATA_PANEL_PERIOD_S=2 \
    STRATA_LOG=/dev/null python3 scripts/metrics-writer.py &   # пишет panel-data.js
  (cd web-native && python3 -m http.server 8093)               # открыть :8093
Состояние циклится: idle (12 c) -> reading (5 c) -> generating (остальное).
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("DEMO_PORT", "8088"))
T0 = time.time()
MODEL = "ornith-1.5-35b-A3B-APEX-MTP-I-Quality (demo)"

REQUESTS = [
    {
        "id": "req-demo-1", "path": "/v1/chat/completions", "state": "done", "model": MODEL,
        "started_at": time.time() - 240, "wallclock_s": 14.32, "load_s": 4.21, "queue_s": 0.0,
        "first_token_s": 0.42, "format": "chat",
        "timings": {"predicted_n": 512, "predicted_ms": 10640},
        "usage": {"prompt_tokens": 8102, "completion_tokens": 512},
        "prompt": "Перепиши модуль загрузки моделей на asyncio: сейчас он блокирует UI-поток...",
        "answer": "Вот переработанная версия: `load_model()` стал корутиной, веса читаются чанками...",
    },
    {
        "id": "req-demo-2", "path": "/v1/messages", "state": "done", "model": MODEL,
        "started_at": time.time() - 95, "wallclock_s": 6.05, "load_s": 0.0, "queue_s": 0.1,
        "first_token_s": 0.11, "format": "messages",
        "timings": {"predicted_n": 180, "predicted_ms": 3640},
        "usage": {"prompt_tokens": 1240, "completion_tokens": 180},
        "prompt": "Добавь в fan-gpu поддержку нескольких карт и обратный вызов при перегреве.",
        "answer": "Расширил цикл по gpu_hwmons: каждая карта получает свой pwm; при >= 84C вызывается on_overheat...",
    },
    {
        "id": "req-demo-3", "path": "/v1/chat/completions", "state": "done", "model": MODEL,
        "started_at": time.time() - 12, "wallclock_s": 3.4, "load_s": 0.0, "queue_s": 0.0,
        "first_token_s": 0.09, "format": "chat",
        "timings": {"predicted_n": 64, "predicted_ms": 1250},
        "usage": {"prompt_tokens": 512, "completion_tokens": 64},
        "prompt": "Коротко: что показывает %util диска?",
        "answer": "Долю времени, когда диск был занят обслуживанием запросов; у SSD устойчивые >80% — узкое место.",
    },
]

EXPERTS = {"vram": 5452, "total": 10496, "ram": 5044, "disk": 0}


def _state() -> str:
    ph = (time.time() - T0) % 34
    return "reading" if ph < 5 else ("idle" if ph < 17 else "generating")


def _live() -> dict:
    st = _state()
    busy = st != "idle"
    started = time.time() - (34 - ((time.time() - T0) % 34)) if busy else None
    live = {
        "state": st, "queued": 0, "phase": "стрим ответа" if st == "generating" else ("читаю промпт" if st == "reading" else None),
        "prompt_tokens": 8102 if busy else None, "prompt_read": None, "prompt_total": None,
        "generated": None, "max_tokens": None, "elapsed_s": None, "tok_s": None,
        "tok_s_mean": None, "prefill_tok_s_mean": None, "reused": None, "tok_s_window_s": None,
    }
    if st == "reading":
        live["prompt_read"], live["prompt_total"] = 3400 + int((time.time() - T0) % 34) * 900, 8102
    if st == "generating":
        done = int((time.time() - T0) % 34) - 5
        live["generated"] = min(512, done * 45)
        live["max_tokens"] = 512
        live["elapsed_s"] = round(done + 0.4, 1)
        live["tok_s"] = round(48 + 9 * math.sin(time.time() / 15), 1)
        live["tok_s_mean"] = round(44 + 4 * math.sin(time.time() / 21), 1)
        live["prefill_tok_s_mean"] = 305
        live["reused"] = 7600
        live["tok_s_window_s"] = 4.0
        started = time.time() - done
    return live


def metrics() -> dict:
    t = time.time()
    st = _state()
    return {
        "service": "strata", "demo": True,
        "live": _live(),
        "engine": {"model": MODEL, "max_context": 131072, "version": "strata-poly (demo)", "batch": 0},
        "hardware": {
            "gpu_util": int(93 + 5 * math.sin(t / 7)) if st == "generating" else int(4 + 3 * math.sin(t / 9)),
            "gpu_mem_used": 10150, "gpu_mem_total": 16368,
            "gpu_temp": int(66 + 4 * math.sin(t / 17)), "gpu_power": int(205 + 18 * math.sin(t / 11)),
            "ram_used": 11.4 * 2**30, "ram_total": 32 * 2**30,
            "disk_read": round(max(0.0, 0.6 + 0.5 * math.sin(t / 9)) * 2**20, 0),
            "cpu_pct": int(38 + 12 * math.sin(t / 13)),
        },
        "hardware_static": {"gpu_name": "AMD Instinct MI50 (demo)", "driver": "rocm 10.1"},
        "experts": EXPERTS,
        "cache_max_tokens": 131072,
        "totals": {"requests": 3, "prompt_tokens": 9854, "completion_tokens": 756},
        "requests": [r["id"] for r in REQUESTS],
        "uptime_s": int(time.time() - T0),
    }


def status() -> dict:
    m = metrics()
    return {
        "service": "strata", "model": MODEL, "loaded": True, "auto_load": True,
        "engine": "strata-poly (demo)", "started": int(T0), "uptime_s": m["uptime_s"],
        "cache_max_tokens": 131072, "context": {"native": 131072, "max_positions": 131072},
        "concurrency": {"serving": 1, "requested": 1},
        "dialects": ["/v1/chat/completions", "/v1/messages", "/v1/responses"],
        "vision": {"enabled": True, "available": True, "error": None},
        "image_generation": {"enabled": True},
        "activity": {"requests": 3, "in_flight": 1 if _state() != "idle" else 0, "last_request_at": int(time.time() - 12)},
        "machine": {"gpu": {"name": "AMD Instinct MI50 (demo)", "used_mib": 10150, "total_mib": 16368,
                            "util_pct": m["hardware"]["gpu_util"], "temp_c": m["hardware"]["gpu_temp"],
                            "power_w": m["hardware"]["gpu_power"]},
                    "ram": {"used_gib": 11.4, "total_gib": 32.0}},
    }


def expert_heat() -> dict:
    cols, rows = 64, 3
    t = time.time()
    heat = [[max(0, min(255, int(120 * (0.5 + 0.5 * math.sin(r * 3 + c / 9 + t / 25))))) for c in range(cols)] for r in range(rows)]
    return {"saved": True, "demo": True, "cols": cols, "rows": rows, "heat": heat,
            "note": "demo: темнее = эксперт использован чаще"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path, _, qs = self.path.partition("?")
        q = dict(p.split("=", 1) for p in qs.split("&") if "=" in p)
        if path == "/health":
            self._send({"status": "ok", "model": MODEL, "max_context": 131072, "images": True,
                        "api_key": False, "api_monitor": True, "loaded": True, "demo": True})
        elif path == "/metrics":
            self._send(metrics())
        elif path == "/v1/status":
            self._send(status())
        elif path == "/api/requests":
            rid = q.get("id")
            if rid:
                det = next((r for r in REQUESTS if r["id"] == rid), None)
                self._send(det or {"error": {"message": "запрос не найден (demo)"}} if det else {"error": {"message": "запрос не найден (demo)"}}, 200 if det else 404)
            else:
                self._send({"requests": REQUESTS, "demo": True})
        elif path == "/api/expert-heat":
            self._send(expert_heat())
        elif path == "/api/models":
            self._send({"models": [
                {"id": MODEL, "status": "loaded", "demo": True},
                {"id": "gemma-4-26b-a4b-iq4xs (demo)", "status": "unloaded", "demo": True},
            ], "current": MODEL})
        else:
            self._send({"error": {"message": f"demo-бэкенд: {path} не реализован"}}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(n) if n else b"{}"
        if self.path == "/v1/images/generations":
            try:
                req = json.loads(body.decode() or "{}")
            except ValueError:
                req = {}
            prompt = str(req.get("prompt", ""))[:80]
            self._send({"data": [{"url": "/v1/images/files/demo-1.png"}],
                        "note": f"demo: картинка для «{prompt}» не генерируется", "demo": True})
        elif self.path == "/api/models/unload":
            self._send({"status": "unloaded", "demo": True})
        elif self.path == "/api/models/load":
            try:
                req = json.loads(body.decode() or "{}")
            except ValueError:
                req = {}
            name = str(req.get("model", "?"))
            self._send({"status": "switching", "model": name, "demo": True})
        else:
            self._send({"error": {"message": "demo-бэкенд: POST только /v1/images/generations, /api/models/load|unload"}}, 404)


if __name__ == "__main__":
    print(f"[demo-restrata] :{PORT} — native-shape эндпоинты с синтетикой", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
