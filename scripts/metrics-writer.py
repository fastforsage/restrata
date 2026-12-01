#!/usr/bin/env python3
"""Писатель /data/metrics.json — данные вкладки «Система» дашборда :8087 о движке.

Запускается внутри контейнера restrata (docker-compose.run.yml bootstrap или
entrypoint.sh образа) рядом с сервером: раз в 5 с читает хвост лога движка
(эксперты в VRAM, ток/с, expert cache hit, время загрузки) и /proc процесса
strata-poly (VmLck/VmRSS/VmSwap), затем атомарно перезаписывает JSON.

Только чтение лога и /proc; единственная запись — сам /data/metrics.json.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import time

OUT = os.environ.get("STRATA_METRICS_FILE", "/data/metrics.json")
LOG = os.environ.get("STRATA_LOG", "/data/strata.log")
MODEL = os.environ.get("STRATA_METRICS_MODEL", "")
MAXCTX = os.environ.get("STRATA_METRICS_CTX", "")
PERIOD = float(os.environ.get("STRATA_METRICS_PERIOD_S", "5"))

RE_EXPERTS = re.compile(r"(\d+) of (\d+) routed experts in VRAM")
RE_TPS = re.compile(r"done: .*?\(([0-9.]+) tok/s\)")
RE_HIT = re.compile(r"expert cache ([0-9.]+)% hit")
RE_LOADED = re.compile(r"loaded in ([0-9.]+) s")
RE_NICE = re.compile(r"engine priority: nice \+(\d+)")


def engine_status_path() -> pathlib.Path | None:
    """PID процесса strata-poly по /proc/*/cmdline (движок — ребёнок сервера)."""
    for p in pathlib.Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            cmd = (p / "cmdline").read_bytes().decode(errors="replace")
        except OSError:
            continue
        if "strata-poly" in cmd:
            return p / "status"
    return None


def snapshot() -> dict:
    d: dict = {
        "model": MODEL, "max_context": None, "loaded": False, "load_s": None,
        "experts": None, "decode_tps": None, "expert_hit_pct": None,
        "engine_nice": None, "vmlck_gib": None, "vmrss_gib": None, "vmswap_gib": None,
    }
    if MAXCTX.isdigit():
        d["max_context"] = int(MAXCTX)
    try:
        lines = pathlib.Path(LOG).read_text(errors="replace").splitlines()[-200:]
    except OSError:
        lines = []
    for ln in reversed(lines):  # новые строки в конце — берём последние вхождения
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
    st = engine_status_path()
    if st:
        try:
            for ln in st.read_text(errors="replace").splitlines():
                if ln.startswith("VmLck:"):
                    d["vmlck_gib"] = round(int(ln.split()[1]) / 1048576, 2)
                elif ln.startswith("VmRSS:"):
                    d["vmrss_gib"] = round(int(ln.split()[1]) / 1048576, 2)
                elif ln.startswith("VmSwap:"):
                    d["vmswap_gib"] = round(int(ln.split()[1]) / 1048576, 2)
        except OSError:
            pass
    return d


if __name__ == "__main__":
    print(f"[metrics-writer] {OUT} каждые {PERIOD:.0f} с из {LOG}", flush=True)
    while True:
        try:
            snap = snapshot()
            tmp = OUT + ".tmp"
            pathlib.Path(tmp).write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, OUT)  # атомарно: агент не увидит полузаписанный JSON
        except Exception as exc:  # не умираем: лог/диск могли временно пропасть
            print(f"[metrics-writer] {exc}", flush=True)
        time.sleep(PERIOD)
