#!/workspace/.venv/bin/python -u
"""Default container entrypoint for fastforsage/restrata-gfx906."""
from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time

# If explicit command arguments are passed (e.g. `docker run ... restrata --help` or `bash`), execute them directly.
if len(sys.argv) > 1:
    os.execvp(sys.argv[1], sys.argv[1:])

os.environ.pop("STRATA_API_KEY", None)
PY = "/workspace/.venv/bin/python"
TERM = pathlib.Path("/workspace/terminal")
EXE = "/usr/local/bin/strata-poly"
PORT = int(os.environ.get("STRATA_PORT") or "8085")
START_AT = time.time()  # момент старта бутстрапа — для scripts/startup-watcher.py
Q8_ARCHS = {
    "qwen35moe",
    "qwen4exp",
    "clover_moe",
    "kolibri1",
    "flint",
    "lfm2moe",
    "laguna",
    "inkling2_loop",
    "inkling2",
}


def find_gguf(root: pathlib.Path) -> pathlib.Path | None:
    if not root.is_dir():
        return None
    files = sorted(p for p in root.rglob("*.gguf") if p.is_file())
    usable = []
    for p in files:
        low = p.name.lower()
        if "mmproj" in low or "draft" in low or low == "nvidia-nemotron-3.5-lightning-30b-a3b-q4_0.gguf":
            continue
        m = re.search(r"-(\d{5})-of-(\d{5})\.gguf\Z", low)
        if m and int(m.group(1)) != 1:
            continue
        usable.append(p)
    return usable[0] if usable else None


def read_arch(gguf: pathlib.Path) -> str:
    try:
        sys.path.insert(0, str(TERM / "tools"))
        from gguf_reader import GGUFFile

        return str(GGUFFile(gguf).metadata.get("general.architecture") or "")
    except Exception as exc:
        print(f"[restrata] warning: could not read GGUF metadata ({exc})", flush=True)
        return ""


def strip_legacy_args(args: list[str]) -> list[str]:
    out, i = [], 0
    while i < len(args):
        if args[i] == "--expert-cache":
            i += 2 if i + 1 < len(args) and not args[i + 1].startswith("--") else 1
            continue
        if args[i].startswith("--expert-cache="):
            i += 1
            continue
        out.append(args[i])
        i += 1
    return out


def arg_value(args: list[str], flag: str) -> str | None:
    for i, item in enumerate(args):
        if item == flag and i + 1 < len(args):
            return args[i + 1]
        if item.startswith(flag + "="):
            return item.split("=", 1)[1]
    return None


cfg_env = (os.environ.get("STRATA_CONFIG") or "").strip()
cfg: dict = {}
if cfg_env:
    cfg_file = pathlib.Path(cfg_env)
    if not cfg_file.is_file():
        print(f"[restrata] ERROR: STRATA_CONFIG={cfg_file} not found", file=sys.stderr, flush=True)
        sys.exit(2)
    cfg = json.loads(cfg_file.read_text(encoding="utf-8-sig"))

saved_args = strip_legacy_args([str(x) for x in cfg.get("args", [])])
model_str = (os.environ.get("STRATA_MODEL") or "").strip() or arg_value(saved_args, "--model")
model_path = pathlib.Path(model_str) if model_str else find_gguf(pathlib.Path("/models"))

if model_path is None or not model_path.is_file():
    print(
        "[restrata] ERROR: GGUF-модель не найдена в /models.\n"
        "[restrata] Положите .gguf в примонтированную папку /models или задайте STRATA_MODEL=/models/<файл>.gguf.",
        file=sys.stderr,
        flush=True,
    )
    time.sleep(15)
    sys.exit(1)

slug = re.sub(r"-00001-of-\d{5}\Z", "", model_path.stem.lower())
slug = re.sub(r"[^a-z0-9._-]+", "-", slug).strip("-") or "model"
pack_dir = pathlib.Path("/data/packs") / slug
tok_dir = pathlib.Path(cfg["tokenizer"]) if cfg.get("tokenizer") else (pack_dir / "tokenizer")

if not (tok_dir / "vocab.json").is_file():
    tok_parent = tok_dir.parent if tok_dir.name == "tokenizer" else pack_dir
    tok_parent.mkdir(parents=True, exist_ok=True)
    print(f"[restrata] Извлечение токенизатора из {model_path.name} -> {tok_parent}/tokenizer ...", flush=True)
    subprocess.run(
        [PY, str(TERM / "tools" / "strata_tokenizer.py"), "--gguf", str(model_path), "--out", str(tok_parent)],
        check=True,
    )
    tok_dir = tok_parent / "tokenizer"

profile_path = pack_dir / "expert-profile.txt"
pack_dir.mkdir(parents=True, exist_ok=True)

if not cfg_env:
    ctx = (os.environ.get("STRATA_CONTEXT") or "65536").strip()
    vram_res = (os.environ.get("STRATA_VRAM_RESERVE_MIB") or "1024").strip()
    ram_exp = (os.environ.get("STRATA_RAM_EXPERTS_MIB") or "").strip()
    conv_cache = (os.environ.get("STRATA_CONV_CACHE_MIB") or "auto").strip()
    kv_req = (os.environ.get("STRATA_KV") or "auto").strip().lower()
    extra = (os.environ.get("STRATA_EXTRA_ARGS") or "").strip()

    args = [
        "--model",
        str(model_path),
        "--max-context",
        ctx,
        "--expert-profile",
        str(profile_path),
        "--vram-reserve-mib",
        vram_res,
    ]
    if ram_exp:
        args += ["--ram-experts-mib", ram_exp]
    if conv_cache and conv_cache != "0":
        args += ["--conversation-cache-mib", conv_cache]

    if kv_req == "auto":
        arch = read_arch(model_path)
        kv_eff = "q8_0" if arch in Q8_ARCHS else "fp16"
        print(f"[restrata] Архитектура GGUF: {arch or 'unknown'} -> KV cache: {kv_eff}", flush=True)
    else:
        kv_eff = kv_req
    if kv_eff and kv_eff != "fp16":
        args += ["--kv", kv_eff]

    if extra:
        args += shlex.split(extra)
else:
    args = saved_args
    if arg_value(args, "--model") is None:
        args = ["--model", str(model_path), *args]
    if arg_value(args, "--expert-profile") is None:
        args += ["--expert-profile", str(profile_path)]

cfg.update(
    {
        "exe": EXE,
        "backend": "hip",
        "args": args,
        "cwd": str(TERM),
        "tokenizer": str(tok_dir),
        "model_name": cfg.get("model_name") or slug,
        "display_name": cfg.get("display_name") or model_path.stem,
        "log": cfg.get("log") or "/data/strata.log",
        "lib_dirs": cfg.get("lib_dirs") or ["/opt/rocm/lib"],
        "host": "0.0.0.0",
        "port": PORT,
    }
)

# Keep the selected model's verified projector across generated auto-configs.
# Never substitute another model's projector or override an explicit config.
if not cfg_env:
    vision_config = pathlib.Path("/work") / f"strata-{slug}.json"
    try:
        saved = json.loads(vision_config.read_text(encoding="utf-8-sig"))
        vis = saved.get("vision")
        saved_model = arg_value([str(x) for x in saved.get("args", [])], "--model")
        if (isinstance(vis, dict) and saved_model and
                pathlib.Path(saved_model).resolve() == model_path.resolve() and
                vis.get("model") == str(model_path) and
                vis.get("mmproj") and pathlib.Path(vis["mmproj"]).is_file()):
            cfg["vision"] = vis
    except (OSError, ValueError, TypeError):
        pass

gpus_raw = (os.environ.get("STRATA_GPUS") or "").strip()
if gpus_raw:
    gpu_ids = [int(x.strip()) for x in gpus_raw.split(",") if x.strip()]
    if len(gpu_ids) >= 2:
        cfg["gpu"] = gpu_ids
        cfg["gpus_asked"] = True
        cfg["layer_split"] = (os.environ.get("STRATA_LAYER_SPLIT") or "auto").strip()
    elif len(gpu_ids) == 1:
        cfg["gpu"] = gpu_ids[0]
        cfg["gpus_asked"] = True

env_block = dict(cfg.get("env") or {})
env_block.setdefault("HSA_USERPTR_FOR_PAGED_MEM", "0")
env_block.setdefault("HSA_SVM_FOR_PAGED_MEM", "0")
env_block.setdefault("GPU_MAX_HW_QUEUES", "1")
env_block.setdefault("STRATA_WATCHDOG_S", os.environ.get("STRATA_WATCHDOG_S") or "300")
cfg["env"] = env_block

pathlib.Path("/work").mkdir(parents=True, exist_ok=True)
out_cfg = pathlib.Path("/work/strata-auto.json")
out_cfg.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

srv_cmd = [
    PY,
    str(TERM / "serve" / "server.py"),
    "--engine",
    "strata",
    "--config",
    str(out_cfg),
    "--host",
    "0.0.0.0",
    "--port",
    str(PORT),
    "--api-monitor",
]
api_tok = (os.environ.get("STRATA_API_TOKEN") or "").strip()
if api_tok:
    srv_cmd += ["--api-key", api_tok]
else:
    srv_cmd.append("--no-api-key")

parallel = int((os.environ.get("STRATA_PARALLEL") or "1").strip() or "1")
if parallel > 1:
    srv_cmd += ["--parallel", str(parallel)]
if (os.environ.get("STRATA_LAZY") or "").strip().lower() in ("1", "true", "yes", "on"):
    srv_cmd.append("--lazy")
idle_unload = (os.environ.get("STRATA_IDLE_UNLOAD") or "").strip()
if idle_unload:
    srv_cmd += ["--idle-unload", idle_unload]

print(f"[restrata] Старт сервера PolyStrata на 0.0.0.0:{PORT} с моделью {model_path.name}", flush=True)

# Живые данные панели (встроена в родной веб :8085): один процесс-писатель
# рядом с сервером; файлы панели приходят из образа или монтов compose.
writer_env = {
    "STRATA_PANEL_JSON": "/workspace/terminal/serve/web/panel-data.js",
    "STRATA_LOG": str(cfg.get("log") if isinstance(cfg.get("log"), str) else "/data/strata.log"),
    "STRATA_METRICS_MODEL": slug,
}
if "ctx" in dir():
    writer_env["STRATA_METRICS_CTX"] = str(ctx)
try:
    subprocess.Popen([PY, "/workspace/metrics-writer.py"], env={**os.environ, **writer_env})
    print("[restrata] metrics-writer запущен (панель родного веба обновляется каждые 2 с)", flush=True)
except OSError as exc:
    print(f"[restrata] metrics-writer не запущен ({exc})", flush=True)

# Enable the downloads API for direct image runs as well as Compose runs.
patcher = pathlib.Path("/workspace/patch-server-downloads.py")
downloader = pathlib.Path("/workspace/downloader.py")
if patcher.is_file():
    try:
        result = subprocess.run([PY, str(patcher), str(TERM / "serve" / "server.py")],
                                capture_output=True, text=True, timeout=60)
        lines = (result.stdout or result.stderr or "").strip().splitlines()
        print(f"[restrata] {lines[-1] if lines else 'patch-server-downloads: no output'}", flush=True)
        if result.returncode:
            print(f"[restrata] patch-server-downloads failed: {result.returncode}", flush=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"[restrata] patch-server-downloads failed: {exc}", flush=True)
if downloader.is_file():
    try:
        subprocess.Popen([PY, str(downloader)], env={**os.environ,
            "MODELS_DIR": "/models", "DOWNLOADER_HOST": "127.0.0.1",
            "DOWNLOADER_PORT": "8091", "STRATA_API_TOKEN": api_tok})
        print("[restrata] downloader запущен (127.0.0.1:8091)", flush=True)
    except OSError as exc:
        print(f"[restrata] downloader не запущен ({exc})", flush=True)

# Путь лога — в окружение server.py: done-строки в файл дублирует врезка
# patch-server-downloads.py (проход done→log), панель/Benchmark читают их оттуда.
os.environ.setdefault("STRATA_LOG", str(cfg.get("log") if isinstance(cfg.get("log"), str) else "/data/strata.log"))

# Наблюдатель старта: сам бутстрап после os.execv не существует, а он — отдельный
# процесс: дождётся /health (loaded=true) и напечатает итоговое время в лог.
try:
    subprocess.Popen([PY, "/workspace/startup-watcher.py"],
                     env={**os.environ, "RESTRATA_START_AT": str(START_AT)})
except OSError as exc:
    print(f"[restrata] наблюдатель старта не запущен ({exc})", flush=True)

os.execv(PY, srv_cmd)
