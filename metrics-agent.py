#!/usr/bin/env python3
"""metrics-agent: телеметрия + единая веб-панель restrata (:8087), ОДИН КОНТЕЙНЕР.

Живёт ВНУТРИ основного контейнера restrata рядом с сервером (bootstrap запускает его
через subprocess.Popen перед exec server.py; процесс переживает exec как ребёнок
сервера). Цель прокси — 127.0.0.1:8085, тот же netns.

Собирает (без root, читая sysfs/procfs):
  * VRAM/температуры/питание AMD из /sys/class/drm/card*/device (файлы mem_info_vram_*, hwmon);
  * вентиляторы: турбина GPU (amdgpu hwmon: fan1_input/pwm1/pwm1_enable) и чипы материнской
    платы (nct6775/it87/... — нужны загруженные на ХОСТЕ модули ядра, иначе их не видно)
    из /sys/class/hwmon (как node_exporter — без привилегий);
  * CPU/RAM хоста из /proc/meminfo, loadavg;
  * метрики диска (как в OCCT Disk Test): IOPS, MiB/s, %util по /proc/diskstats;
  * статистику движка — /data/metrics.json, который пишет metrics-writer.py (рядом).
  * /proxy/* — прокси на restrata (whitelist GET: /health, /v1/status, /metrics,
    /api/requests, /api/expert-heat, /api/models) — вкладки «Монитор»/«Requests»/
    «Эксперты» живут с одного порта :8087 без CORS.
    POST проходит только: /v1/images/generations (генерация картинок),
    /api/models/load и /api/models/unload (управление моделью из единого интерфейса;
    у этих эндпоинтов сервер проверяет JSON + отсутствие чужого Origin — серверный
    прокси без Origin проходит, CSRF не открывается).

Дашборд (dashboard.html) забирает /api/metrics и /proxy/* раз в 2 с.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("METRICS_PORT", "8087"))
STRATA_URL = os.environ.get("STRATA_INTERNAL_URL", "http://127.0.0.1:8085")
METRICS_FILE = os.environ.get("STRATA_METRICS_FILE", "/data/metrics.json")
HWMON_ROOT = os.environ.get("STRATA_HWMON_ROOT", "/sys/class/hwmon")  # для тестов
DRM_ROOT = os.environ.get("STRATA_DRM_ROOT", "/sys/class/drm")        # для тестов
DASHBOARD_PATH = os.environ.get("STRATA_DASHBOARD", "/web/dashboard.html")
DISK_INTERVAL_S = 2.0

# прокси на restrata: GET только эти пути, запрос с другими путями не проходит
PROXY_GET = {
    "/proxy/health": "/health",
    "/proxy/status": "/v1/status",
    "/proxy/metrics": "/metrics",            # то, чем питается вкладка «Монитор» нативного веба
    "/proxy/requests": "/api/requests",      # API-монитор (вкладка Requests); query передаётся как есть (?id=)
    "/proxy/expert-heat": "/api/expert-heat",
    "/proxy/models": "/api/models",
}
PROXY_POST = {
    "/proxy/images": "/v1/images/generations",
    "/proxy/models-load": "/api/models/load",      # {"model": "<name>"} — выбор модели
    "/proxy/unload": "/api/models/unload",         # выгрузка модели из единого интерфейса
}
PROXY_CACHE_TTL = 1.0  # секунды: вкладки опрашивают раз в 2 с, restrata не дёргаем чаще
DEMO = os.environ.get("STRATA_DEMO", "") == "1"  # синтетические данные вместо sysfs (превью UI)

# ---------------------------------------------------------------- diskstats
def snapshot_diskstats():
    """device -> (reads, sectors_read, writes, sectors_written, io_ticks_ms)."""
    out = {}
    try:
        with open("/proc/diskstats", encoding="utf-8") as f:
            for line in f:
                p = line.split()
                if len(p) < 19:
                    continue
                name = p[2]
                if name.startswith(("loop", "ram", "sr", "dm-", "zram")):
                    continue
                out[name] = (
                    int(p[3]), int(p[5]), int(p[7]), int(p[9]), int(p[12]) if len(p) > 12 else 0,
                )
    except OSError:
        pass
    return out


class DiskRates:
    def __init__(self):
        self.prev = snapshot_diskstats()
        self.t_prev = time.monotonic()

    def step(self):
        now = snapshot_diskstats()
        t = time.monotonic()
        dt = max(t - self.t_prev, 1e-6)
        self.t_prev = t
        rows = []
        for dev, cur in now.items():
            old = self.prev.get(dev)
            if old is None:
                continue
            dr, dsr, dw, dsw, dticks = (c - o for c, o in zip(cur, old))
            r_iops = dr / dt
            w_iops = dw / dt
            r_mibs = dsr * 512 / dt / 1048576
            w_mibs = dsw * 512 / dt / 1048576
            util = min(dticks / dt / 10.0, 100.0)  # ms busy / ms interval -> %
            if r_iops < 0.01 and w_iops < 0.01 and r_mibs < 0.01 and w_mibs < 0.01:
                continue
            rows.append({
                "dev": dev, "r_iops": round(r_iops, 1), "w_iops": round(w_iops, 1),
                "r_mibs": round(r_mibs, 1), "w_mibs": round(w_mibs, 1),
                "util_pct": round(util, 1),
            })
        self.prev = now
        rows.sort(key=lambda r: (r["util_pct"], r["r_mibs"] + r["w_mibs"]), reverse=True)
        return rows[:6]


# ---------------------------------------------------------------- host gpu/cpu
def gpu_cards():
    cards = []
    base = DRM_ROOT
    if not os.path.isdir(base):
        return cards
    for name in sorted(os.listdir(base)):
        if not name.startswith("card") or name[-1].isdigit() is False:
            continue
        d = os.path.join(base, name, "device")
        used_f = os.path.join(d, "mem_info_vram_used")
        if not os.path.isfile(used_f):
            continue
        def rd(f, default=0):
            try:
                return int(open(f).read().strip())
            except Exception:
                return default
        card = {"card": name,
                "vram_used_gib": round(rd(used_f) / 1073741824, 2),
                "vram_total_gib": round(rd(os.path.join(d, "mem_info_vram_total")) / 1073741824, 2)}
        # hwmon: temp1_input, power1_average
        for hw in sorted(os.listdir(os.path.join(d, "hwmon"))) if os.path.isdir(os.path.join(d, "hwmon")) else []:
            hf = os.path.join(d, "hwmon", hw)
            t = rd(os.path.join(hf, "temp1_input"), -1)
            if t >= 0:
                card["temp_c"] = round(t / 1000)
            p = rd(os.path.join(hf, "power1_average"), -1)
            if p >= 0:
                card["power_w"] = round(p / 1e6, 1)
            break
        cards.append(card)
    return cards


def host_cpu_ram():
    mem = {}
    try:
        for line in open("/proc/meminfo", encoding="utf-8"):
            k, _, tail = line.partition(":")
            mem[k.strip()] = int(tail.strip().split()[0]) * 1024
    except OSError:
        return {}
    load = ""
    try:
        load = " ".join(open("/proc/loadavg").read().split()[:3])
    except OSError:
        pass
    total = mem.get("MemTotal", 0)
    avail = mem.get("MemAvailable", 0)
    return {
        "ram_total_gib": round(total / 1073741824, 1),
        "ram_avail_gib": round(avail / 1073741824, 1),
        "ram_used_pct": round(100 * (total - avail) / total, 1) if total else 0,
        "loadavg": load,
    }


# ---------------------------------------------------------------- fans (gpu + board hwmon)
def _read_int(root: str, name: str):
    try:
        with open(os.path.join(root, name), encoding="utf-8") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def _hwmon_entries(hf: str):
    """fanN_input + pwmN + pwmN_enable одного hwmon-чипа, спаренные по номеру."""
    fans = {}
    try:
        names = sorted(os.listdir(hf))
    except OSError:
        return []
    for n in names:
        m = re.fullmatch(r"(fan\d+)_input", n)
        if m:
            fans.setdefault(m.group(1), {})["rpm"] = _read_int(hf, n)
    for n in names:
        m = re.fullmatch(r"(pwm\d+)", n)
        if m:
            fan = "fan" + m.group(1)[3:]  # pwm1 <-> fan1
            fans.setdefault(fan, {})
            fans[fan]["pwm"] = _read_int(hf, n)
            en = _read_int(hf, n + "_enable")
            fans[fan]["mode"] = {0: "off", 1: "manual"}.get(en, "auto" if en is not None else None)
    out = []
    for label in sorted(fans):
        d = fans[label]
        d["fan"] = label
        out.append(d)
    return out


def fan_survey():
    """Вентиляторы хоста. GPU = hwmon с device->drm symlink (amdgpu); остальное = материнка.

    Чипы платы появляются ТОЛЬКО если на хосте загружены модули ядра (nct6775, it87,
    ipmi...): sysfs показывает тот же вид, что и хост. Без модуля RPM материнки из
    контейнера не вытащить — это ограничение ядра, не контейнера.
    """
    gpu, board = [], []
    if not os.path.isdir(HWMON_ROOT):
        return {"gpu": gpu, "board": board}
    for hw in sorted(os.listdir(HWMON_ROOT), key=lambda s: (len(s), s)):
        hf = os.path.join(HWMON_ROOT, hw)
        chip = ""
        try:
            with open(os.path.join(hf, "name"), encoding="utf-8") as f:
                chip = f.read().strip()
        except OSError:
            pass
        entries = _hwmon_entries(hf)
        if not entries:
            continue  # coretemp/k10temp — без вентиляторов
        is_gpu = os.path.exists(os.path.join(hf, "device")) and "drm" in os.path.realpath(
            os.path.join(hf, "device"))
        row = {"chip": chip or hw, "hwmon": hw, "fans": entries}
        if is_gpu:
            gpu.append(row)
        else:
            board.append(row)
    return {"gpu": gpu, "board": board}


# ---------------------------------------------------------------- strata status + engine file
def strata_status():
    """Читает /data/metrics.json, который restrata-контейнер обновляет (vmLck и др.)."""
    out = {}
    try:
        with open(METRICS_FILE, encoding="utf-8") as f:
            out = json.load(f)
    except Exception:
        pass
    return out


# ---------------------------------------------------------------- demo (превью без железа)
def _demo_gpu() -> list:
    t = time.time()
    return [{
        "card": "card0",
        "vram_used_gib": round(9.85 + 0.3 * math.sin(t / 23), 2),
        "vram_total_gib": 16.0,
        "temp_c": round(66 + 4 * math.sin(t / 17)),
        "power_w": round(205 + 18 * math.sin(t / 11), 1),
    }]


def _demo_fans() -> dict:
    t = time.time()
    return {
        "gpu": [{"chip": "amdgpu", "hwmon": "hwmon0", "fans": [
            {"fan": "fan1", "rpm": int(4300 + 220 * math.sin(t / 13)), "pwm": 166, "mode": "manual"},
        ]}],
        "board": [{"chip": "nct6775", "hwmon": "hwmon1", "fans": [
            {"fan": "fan1", "rpm": 1180, "pwm": 64, "mode": "auto"},
            {"fan": "fan2", "rpm": 950, "pwm": 128, "mode": "manual"},
        ]}],
    }


def _demo_disks() -> list:
    t = time.time()
    r = max(0.0, 0.6 + 0.5 * math.sin(t / 9))
    return [
        {"dev": "nvme0n1", "r_iops": round(r * 12, 1), "w_iops": 24.0, "r_mibs": round(r, 1), "w_mibs": 2.1, "util_pct": round(min(2 + r, 6), 1)},
        {"dev": "sda", "r_iops": 0.2, "w_iops": 8.0, "r_mibs": 0.0, "w_mibs": 0.4, "util_pct": 0.3},
    ]


def _demo_strata() -> dict:
    t = time.time()
    return {
        "loaded": True, "model": "ornith-1.5-35b (demo)", "max_context": 131072,
        "engine_nice": 0.0, "load_s": 4.2,
        "experts": {"vram": 5452, "total": 10496, "ram": 5044, "disk": 0},
        "decode_tps": round(47 + 11 * math.sin(t / 15), 1),
        "expert_hit_pct": round(95.2 + 0.5 * math.sin(t / 31), 1),
        "vmlck_gib": 8.2, "vmrss_gib": 11.4, "vmswap_gib": 0.0,
    }


rates = DiskRates()
T0 = time.time()

# ---------------------------------------------------------------- proxy to restrata
import urllib.error
import urllib.request

_proxy_cache: dict = {}


def proxy_fetch(path_qs: str, body: bytes | None = None):
    """Whitelist-прокси на restrata. GET кэшируется на PROXY_CACHE_TTL; POST проходит как есть."""
    key = path_qs if body is None else path_qs + "#post"
    now = time.monotonic()
    if body is None:
        hit = _proxy_cache.get(key)
        if hit and now - hit[0] < PROXY_CACHE_TTL:
            return hit[1], hit[2]
    url = STRATA_URL.rstrip("/") + path_qs
    req = urllib.request.Request(
        url, data=body,
        method="POST" if body is not None else "GET",
        headers={"Content-Type": "application/json"} if body is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            status, data = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, data = e.code, e.read()
    except Exception as e:
        return 502, json.dumps({"error": {"message": f"restrata недоступен ({STRATA_URL}): {e}"}}).encode()
    if body is None:
        if len(_proxy_cache) > 64:
            _proxy_cache.clear()
        _proxy_cache[key] = (now, status, data)
    return status, data


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # тихо
        pass

    def _json(self, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path, _, _qs = self.path.partition("?")
        if path in PROXY_POST:
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = 0
            if n <= 0 or n > 262144:  # форма генерации маленькая; больше = мусор
                self._json({"error": {"message": "пустое или слишком большое тело запроса"}})
                return
            status, data = proxy_fetch(PROXY_POST[path], body=self.rfile.read(n))
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self._json({"error": {"message": "POST поддержан только для " + ", ".join(PROXY_POST)}})

    def do_GET(self):
        path, _, qs = self.path.partition("?")
        if path in PROXY_GET:
            fwd = PROXY_GET[path] + (f"?{qs}" if qs else "")
            status, data = proxy_fetch(fwd)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif path == "/api/metrics":
            self._json({
                "ts": time.time(),
                "uptime_s": round(time.time() - T0),
                "demo": DEMO,
                "gpu": _demo_gpu() if DEMO else gpu_cards(),
                "fans": _demo_fans() if DEMO else fan_survey(),
                "host": host_cpu_ram(),
                "disks": _demo_disks() if DEMO else rates.step(),
                "strata": _demo_strata() if DEMO else strata_status(),
            })
        elif path == "/health":
            self._json({"status": "ok", "service": "restrata-metrics"})
        elif path == "/" or path == "/index.html":
            try:
                with open(DASHBOARD_PATH, "rb") as f:
                    body = f.read()
            except OSError:
                body = b"<h1>dashboard.html not mounted</h1>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()


if __name__ == "__main__":
    print(f"[metrics-agent] :{PORT}/api/metrics (disk window {DISK_INTERVAL_S}s)", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
