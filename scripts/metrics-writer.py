#!/usr/bin/env python3
"""Сборщик живых данных для встроенной панели родного веба (:8085).

ЕДИНСТВЕННЫЙ вспомогательный процесс в контейнере restrata (запускается bootstrap'ом,
переживает exec как ребёнок server.py). Раз в 2 с собирает:

  * GPU: /sys/class/drm/card*/device — VRAM, температуры, питание (sysfs AMD);
  * вентиляторы: amdgpu-турбина (fan1/pwm1/pwm1_enable) и чипы платы из /sys/class/hwmon;
  * диски: /proc/diskstats -> r/w IOPS, МиБ/с, %util (методика OCCT Disk Test);
  * хост: /proc/meminfo, loadavg;
  * движок: хвост /data/strata.log (эксперты в VRAM, ток/с, expert cache hit,
    время загрузки, nice) и /proc strata-poly (VmLck/VmRSS/VmSwap);

и атомарно перезаписывает web/panel-data.js в служебном виде:

    window.PANEL_DATA = {...};

Родной сервер :8085 раздаёт serve/web/*.js как статику — вкладка «Система»
(scripts/panel.js в родном index.html) забирает этот файл опросом <script>.
Никаких новых портов, прокси и сервисов: один процесс, один файл.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import time
import urllib.request

DRM_ROOT = os.environ.get("STRATA_DRM_ROOT", "/sys/class/drm")      # для тестов
HWMON_ROOT = os.environ.get("STRATA_HWMON_ROOT", "/sys/class/hwmon")  # для тестов
PROC_ROOT = os.environ.get("STRATA_PROC_ROOT", "/proc")             # для тестов
OUT = os.environ.get("STRATA_PANEL_JSON", "/workspace/terminal/serve/web/panel-data.js")
LOG = os.environ.get("STRATA_LOG", "/data/strata.log")
WORK_DIR = os.environ.get("STRATA_CONFIGS_DIR", "/work")
DATA_DIR = os.environ.get("STRATA_DATA_DIR", "/data")
MODEL = os.environ.get("STRATA_METRICS_MODEL", "")
MAXCTX = os.environ.get("STRATA_METRICS_CTX", "")
PERIOD = float(os.environ.get("STRATA_PANEL_PERIOD_S", "2"))
FAN_CURVE = os.environ.get("STRATA_GPU_FAN_CURVE", "40:30,55:45,65:65,75:85,82:100")

RE_EXPERTS = re.compile(r"(\d+) of (\d+) routed experts in VRAM")
RE_TPS = re.compile(r"done: .*?\(([0-9.]+) tok/s\)")
RE_HIT = re.compile(r"expert cache ([0-9.]+)% hit")
RE_LOADED = re.compile(r"loaded in ([0-9.]+) s")
RE_NICE = re.compile(r"engine priority: nice \+(\d+)")
# сводная строка движка за запрос (regex ENGINE_REQUEST из serve/server_parts/engines.py):
#   prompt 52 tokens = 0 reused + 52 read in 180.5 ms (288.1 tok/s), 44 generated in 1250.0 ms (35.1 tok/s)
RE_ENG_REQ = re.compile(
    r"prompt (\d+) tokens = \d+ reused \+ \d+(?: of \d+)? read in [\d.]+ ms \(([\d.]+) tok/s\), "
    r"(\d+) generated in ([\d.]+) ms \(([\d.]+) tok/s\)")
# строка вытеснения: «expert cache 6375 -> 6004 experts (10.41 GiB)» → GiB на эксперта
RE_GIB = re.compile(r"(\d+) experts \(([\d.]+) GiB\)")


def _read_int(root: str, name: str):
    try:
        return int((pathlib.Path(root) / name).read_text().strip())
    except (OSError, ValueError):
        return None


def _read_text(root: str, name: str):
    try:
        return (pathlib.Path(root) / name).read_text().strip() or None
    except OSError:
        return None


# ------------------------------------------------------------------ GPU
def gpu_cards() -> list:
    cards = []
    base = pathlib.Path(DRM_ROOT)
    if not base.is_dir():
        return cards
    for name in sorted(p.name for p in base.iterdir()):
        if not (name.startswith("card") and name[-1].isdigit()):
            continue
        d = base / name / "device"
        if not (d / "mem_info_vram_used").is_file():
            continue
        card = {
            "card": name,
            "vram_used_gib": round(_read_int(d, "mem_info_vram_used") / 1073741824, 2),
            "vram_total_gib": round((_read_int(d, "mem_info_vram_total") or 0) / 1073741824, 2),
        }
        hw = d / "hwmon"
        if hw.is_dir():
            # все hwmon-entries устройства (не только первый): температуры могут
            # лежать в разных entries — собираем первое встреченное значение каждого
            for entry in sorted(p.name for p in hw.iterdir()):
                e = hw / entry
                if "temp_c" not in card:
                    t = _read_int(e, "temp1_input")
                    if t is not None and t >= 0:
                        card["temp_c"] = round(t / 1000)
                for idx, key in ((2, "temp2_c"), (3, "temp3_c")):  # junction / mem (Vega 20)
                    if key not in card:
                        tv = _read_int(e, f"temp{idx}_input")
                        if tv is not None and tv >= 0:
                            card[key] = round(tv / 1000)
                if "power_w" not in card:
                    p = _read_int(e, "power1_average")
                    if p is not None and p >= 0:
                        card["power_w"] = round(p / 1e6, 1)
        # PCIe-линк из sysfs (например "16.0 GT/s" + "x16" — как в GPU-Z)
        card["link_speed"] = _read_text(d, "current_link_speed")
        card["link_width"] = _read_text(d, "current_link_width")
        cards.append(card)
    # дискретная карта первой: у Ryzen с включённым iGPU card0 — графика ЦП
    # (vram_total ~0.5 GiB, только temp1) — по ней раньше рисовалась «температура ГП»
    cards.sort(key=lambda c: c.get("vram_total_gib") or 0, reverse=True)
    return cards


# ------------------------------------------------------------------ вентиляторы
def _hwmon_entries(hf: pathlib.Path) -> list:
    fans: dict = {}
    try:
        names = sorted(p.name for p in hf.iterdir())
    except OSError:
        return []
    for n in names:
        m = re.fullmatch(r"(fan\d+)_input", n)
        if m:
            fans.setdefault(m.group(1), {})["rpm"] = _read_int(hf, n)
    for n in names:
        m = re.fullmatch(r"pwm(\d+)", n)
        if m:
            fan = "fan" + m.group(1)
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


def fan_survey() -> dict:
    gpu, board = [], []
    if not pathlib.Path(HWMON_ROOT).is_dir():
        return {"gpu": gpu, "board": board}
    for hw in sorted(pathlib.Path(HWMON_ROOT).iterdir(), key=lambda p: (len(p.name), p.name)):
        chip = ""
        try:
            chip = (hw / "name").read_text().strip()
        except OSError:
            pass
        entries = _hwmon_entries(hw)
        if not entries:
            continue
        is_gpu = (chip == "amdgpu") or ("drm" in os.path.realpath(hw / "device")
                                        if (hw / "device").exists() else False)
        row = {"chip": chip or hw.name, "hwmon": hw.name, "fans": entries}
        (gpu if is_gpu else board).append(row)
    return {"gpu": gpu, "board": board}


# ------------------------------------------------------------------ хост
def host_cpu_ram() -> dict:
    mem = {}
    try:
        for line in (pathlib.Path(PROC_ROOT) / "meminfo").read_text().splitlines():
            k, _, tail = line.partition(":")
            mem[k.strip()] = int(tail.strip().split()[0]) * 1024
    except (OSError, ValueError):
        return {}
    load = ""
    try:
        load = " ".join((pathlib.Path(PROC_ROOT) / "loadavg").read_text().split()[:3])
    except OSError:
        pass
    total, avail = mem.get("MemTotal", 0), mem.get("MemAvailable", 0)
    return {
        "ram_total_gib": round(total / 1073741824, 1),
        "ram_avail_gib": round(avail / 1073741824, 1),
        "ram_used_pct": round(100 * (total - avail) / total, 1) if total else 0,
        "loadavg": load,
    }


# ------------------------------------------------------------------ диски
def snapshot_diskstats():
    out = {}
    try:
        for line in (pathlib.Path(PROC_ROOT) / "diskstats").read_text().splitlines():
            p = line.split()
            if len(p) < 19:
                continue
            name = p[2]
            if name.startswith(("loop", "ram", "sr", "dm-", "zram")):
                continue
            out[name] = (int(p[3]), int(p[5]), int(p[7]), int(p[9]), int(p[12]) if len(p) > 12 else 0)
    except (OSError, ValueError):
        pass
    return out


class DiskRates:
    def __init__(self):
        self.prev = snapshot_diskstats()
        self.t_prev = time.monotonic()

    def step(self) -> list:
        now, t = snapshot_diskstats(), time.monotonic()
        dt = max(t - self.t_prev, 1e-6)
        self.t_prev = t
        rows = []
        for dev, cur in now.items():
            old = self.prev.get(dev)
            if old is None:
                continue
            dr, dsr, dw, dsw, dticks = (c - o for c, o in zip(cur, old))
            r_iops, w_iops = dr / dt, dw / dt
            r_mibs, w_mibs = dsr * 512 / dt / 1048576, dsw * 512 / dt / 1048576
            util = min(dticks / dt / 10.0, 100.0)
            if r_iops < 0.01 and w_iops < 0.01 and r_mibs < 0.01 and w_mibs < 0.01:
                continue
            rows.append({"dev": dev, "r_iops": round(r_iops, 1), "w_iops": round(w_iops, 1),
                         "r_mibs": round(r_mibs, 1), "w_mibs": round(w_mibs, 1), "util_pct": round(util, 1)})
        self.prev = now
        rows.sort(key=lambda r: (r["util_pct"], r["r_mibs"] + r["w_mibs"]), reverse=True)
        return rows[:6]


# ------------------------------------------------------------------ движок
# Кумулятивные счётчики по ВСЕМУ strata.log — для вкладки Benchmark (scripts/benchmark.js):
# done_count растёт на каждый «done:», evict_count — на каждое вытеснение
# «expert cache N -> M ... for the VRAM free now». Фронт делает дельту «до/после
# замера»; чтение инкрементальное (от сохранённой позиции), при обрезке лога — пересчёт.
_LOG_POS = 0
_LOG_ID = None
_LOG_PENDING = b""  # незавершённая строка между опросами
_LOG_DONE = 0
_LOG_EVICT = 0
_LOG_TPS = None   # последний done-строкой tok/s/hit по ВСЕМУ файлу (окно в200 строк
_LOG_HIT = None   # может не успеть — свежий swap-лог размывает хвост)
_LOG_REQ = None   # последняя сводка движка: {pp, tg, prompt, gen, gen_s} — prefill/hero Монитора
_LOG_GIB_PER = None  # GiB на одного эксперта (из строки вытеснения) — легенда «где живут эксперты»


def log_counters() -> tuple[int, int]:
    global _LOG_POS, _LOG_ID, _LOG_PENDING, _LOG_DONE, _LOG_EVICT
    global _LOG_TPS, _LOG_HIT, _LOG_REQ, _LOG_GIB_PER
    try:
        with open(LOG, "rb") as f:
            st = os.fstat(f.fileno())
            identity = (st.st_dev, st.st_ino)
            if identity != _LOG_ID or st.st_size < _LOG_POS:
                _LOG_ID, _LOG_POS, _LOG_PENDING = identity, 0, b""
                _LOG_DONE, _LOG_EVICT = 0, 0
                _LOG_TPS, _LOG_HIT, _LOG_REQ, _LOG_GIB_PER = None, None, None, None
            f.seek(_LOG_POS)
            chunk = f.read()
            # Используем фактическую позицию, а не размер из stat: файл может
            # пополняться между stat и read.
            _LOG_POS = f.tell()
    except OSError:
        return _LOG_DONE, _LOG_EVICT
    lines = (_LOG_PENDING + chunk).split(b"\n")
    _LOG_PENDING = lines.pop()
    for raw in lines:
        txt = raw.decode("utf-8", "replace")
        _LOG_DONE += txt.count("done:")
        _LOG_EVICT += txt.count(" for the VRAM free now")
        m = RE_TPS.search(txt)
        if m:
            _LOG_TPS = float(m.group(1))
        m = RE_HIT.search(txt)
        if m:
            _LOG_HIT = float(m.group(1))
        m = RE_ENG_REQ.search(txt)
        if m:
            _LOG_REQ = {"pp": float(m.group(2)), "tg": float(m.group(5)),
                        "prompt": int(m.group(1)), "gen": int(m.group(3)),
                        "gen_s": float(m.group(4)) / 1000.0}
        m = RE_GIB.search(txt)
        if m:
            c, g = int(m.group(1)), float(m.group(2))
            if c > 0:
                _LOG_GIB_PER = g / c
    return _LOG_DONE, _LOG_EVICT


def refresh_active_model() -> bool:
    """Use the live server identity, never startup env, after web model switches."""
    global LOG, MODEL, MAXCTX, _LOG_ID, _LOG_POS, _LOG_PENDING
    global _LOG_DONE, _LOG_EVICT, _LOG_TPS, _LOG_HIT, _LOG_REQ, _LOG_GIB_PER
    try:
        port = int(os.environ.get("STRATA_PORT", "8085"))
        req = urllib.request.Request(f"http://127.0.0.1:{port}/health")
        with urllib.request.urlopen(req, timeout=1) as response:
            health = json.load(response)
        model = health.get("model") if health.get("loaded") else None
        if not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9._-]+", model):
            model = ""
        context = str(health.get("max_context") or "") if model else ""
        log = "/dev/null"
        if model:
            cfg = pathlib.Path(WORK_DIR) / ("strata-" + model + ".json")
            try:
                log_candidate = json.loads(cfg.read_text(encoding="utf-8-sig")).get("log", "")
                if isinstance(log_candidate, str) and os.path.realpath(log_candidate).startswith(os.path.realpath(DATA_DIR) + os.sep):
                    log = log_candidate
            except (OSError, ValueError, AttributeError):
                pass
    except (OSError, ValueError, TypeError, AttributeError):
        model, context, log = "", "", "/dev/null"
    if (model, log) != (MODEL, LOG):
        _LOG_ID, _LOG_POS, _LOG_PENDING = None, 0, b""
        _LOG_DONE = _LOG_EVICT = 0
        _LOG_TPS = _LOG_HIT = _LOG_REQ = _LOG_GIB_PER = None
    MODEL, MAXCTX, LOG = model, context, log
    return bool(model)


def engine_snapshot() -> dict:
    done_count, evict_count = log_counters()
    d: dict = {"loaded": False, "load_s": None, "experts": None, "decode_tps": None,
               "expert_hit_pct": None, "engine_nice": None,
               "vmlck_gib": None, "vmrss_gib": None, "vmswap_gib": None,
               "done_count": None, "evict_count": None,
               "prefill_tps": None, "last_prompt_toks": None,
               "last_gen_toks": None, "last_gen_s": None, "expert_gib": None}
    if MODEL:
        d["model"] = MODEL
    if MAXCTX.isdigit():
        d["max_context"] = int(MAXCTX)
    try:
        lines = pathlib.Path(LOG).read_text(errors="replace").splitlines()[-200:]
    except OSError:
        lines = []
    for ln in reversed(lines):
        if d["decode_tps"] is None:
            m = RE_TPS.search(ln)
            if m:
                d["decode_tps"] = float(m.group(1))
        if d["expert_hit_pct"] is None:
            m = RE_HIT.search(ln)
            if m:
                d["expert_hit_pct"] = float(m.group(1))
        if d["load_s"] is None:
            m = RE_LOADED.search(ln)
            if m:
                d["load_s"] = float(m.group(1))
                d["loaded"] = True
        if d["experts"] is None:
            m = RE_EXPERTS.search(ln)
            if m:
                vram, total = int(m.group(1)), int(m.group(2))
                d["experts"] = {"vram": vram, "total": total, "ram": total - vram, "disk": 0}
        if d["engine_nice"] is None:
            m = RE_NICE.search(ln)
            if m:
                d["engine_nice"] = float(m.group(1))
    # done-строка могла выйти за окно в200 строк — берём последнюю из всего файла
    if d["decode_tps"] is None and _LOG_TPS is not None:
        d["decode_tps"] = _LOG_TPS
    if d["expert_hit_pct"] is None and _LOG_HIT is not None:
        d["expert_hit_pct"] = _LOG_HIT
    if _LOG_REQ:  # сводка движка: prefill/hero-блок Монитора + fallback decode
        d["prefill_tps"] = _LOG_REQ["pp"]
        d["last_prompt_toks"] = _LOG_REQ["prompt"]
        d["last_gen_toks"] = _LOG_REQ["gen"]
        d["last_gen_s"] = _LOG_REQ["gen_s"]
        if d["decode_tps"] is None:
            d["decode_tps"] = _LOG_REQ["tg"]
    if _LOG_GIB_PER is not None:
        d["expert_gib"] = round(_LOG_GIB_PER, 6)
    proc = pathlib.Path(PROC_ROOT)
    for p in proc.iterdir():
        if not p.name.isdigit():
            continue
        try:
            # Do not match a Python bootstrap/server whose command line merely
            # contains the string strata-poly. Inspect executable name/argv[0].
            argv0 = (p / "cmdline").read_bytes().split(b"\0", 1)[0].decode(errors="replace")
            comm = (p / "comm").read_text(errors="replace").strip()
            if comm != "strata-poly" and os.path.basename(argv0) not in ("strata-poly", "restrata"):
                continue
        except OSError:
            continue
        try:
            for ln in (p / "status").read_text(errors="replace").splitlines():
                if ln.startswith("VmLck:"):
                    d["vmlck_gib"] = round(int(ln.split()[1]) / 1048576, 2)
                elif ln.startswith("VmRSS:"):
                    d["vmrss_gib"] = round(int(ln.split()[1]) / 1048576, 2)
                elif ln.startswith("VmSwap:"):
                    d["vmswap_gib"] = round(int(ln.split()[1]) / 1048576, 2)
        except (OSError, ValueError):
            pass
        break
    d["done_count"], d["evict_count"] = done_count, evict_count
    return d


rates = DiskRates()

# ------------------------------------------------------------------ CPU по ядрам
_prev_stat: dict = {}
_prev_stat_t = 0.0


def cpu_info() -> dict:
    """total_pct + cores_pct (дельта /proc/stat между опросами) + имя CPU.

    /proc/stat в контейнере — это статистика хост-ядра: видим те же 8 ядер /
    16 потоков, что HWiNFO. Первый опрос даёт нули (нет дельты), дальше — честные %.
    """
    global _prev_stat, _prev_stat_t
    stat = {}
    try:
        for line in (pathlib.Path(PROC_ROOT) / "stat").read_text().splitlines():
            if not line.startswith("cpu"):
                continue
            label = line.split()[0]          # "cpu" (агрегат) или "cpu0".."cpuN"
            if label == "cpu" or (len(label) > 3 and label[3:].isdigit()):
                p = line.split()
                if len(p) >= 8:
                    stat[label] = tuple(int(x) for x in p[1:8])
    except (OSError, ValueError):
        return {}
    model = ""
    try:
        for line in (pathlib.Path(PROC_ROOT) / "cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    now = time.monotonic()
    if not _prev_stat or now - _prev_stat_t < 0.3:
        _prev_stat, _prev_stat_t = stat, now
        return {"total_pct": 0, "cores_pct": [0] * max(0, len(stat) - 1), "model": model, "threads": max(0, len(stat) - 1)}
    dt_ok = now - _prev_stat_t > 0.3
    total = 0
    if dt_ok and stat.get("cpu") and _prev_stat.get("cpu"):
        d = [c - o for c, o in zip(stat["cpu"], _prev_stat["cpu"])]
        busy = sum(d) - d[3] - d[4]
        total = round(100 * busy / max(1, sum(d)), 1)
    cores = []
    names = sorted((k for k in stat if k != "cpu"), key=lambda s: int(s[3:]))
    for k in names:
        cur, old = stat[k], _prev_stat.get(k)
        if dt_ok and old:
            d = [c - o for c, o in zip(cur, old)]
            busy = sum(d) - d[3] - d[4]
            cores.append(round(100 * busy / max(1, sum(d)), 1))
        else:
            cores.append(0)
    _prev_stat, _prev_stat_t = stat, now
    return {"total_pct": total, "cores_pct": cores, "model": model, "threads": len(cores)}


if __name__ == "__main__":
    print(f"[metrics-writer] {OUT} каждые {PERIOD:.0f} с (панель родного веба :8085)", flush=True)
    while True:
        try:
            active = refresh_active_model()
            engine = engine_snapshot()
            engine["loaded"] = active
            payload = {
                "ts": int(time.time()),
                "gpu": gpu_cards(),
                "fans": fan_survey(),
                "host": host_cpu_ram(),
                "cpu": cpu_info(),
                "disks": rates.step(),
                "strata": engine,
                "fan_curve": FAN_CURVE,
            }
            body = "window.PANEL_DATA = " + json.dumps(payload, ensure_ascii=False) + ";\n"
            tmp = OUT + ".tmp"
            pathlib.Path(tmp).write_text(body, encoding="utf-8")
            os.replace(tmp, OUT)
        except Exception as exc:
            print(f"[metrics-writer] {exc}", flush=True)
        time.sleep(PERIOD)
