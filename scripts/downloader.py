#!/usr/bin/env python3
# =============================================================================
# scripts/downloader.py — restrata downloader: докачка GGUF с Hugging Face в
# каталог моделей прямо из веба (вкладка «Модели», в духе Download-wizard
# конфигуратора strata-gfx906). Компаньон к scripts/download-model.sh:
# те же пресеты, но работает как сервис в контейнере (models-каталог смонтирован)
# и не требует SSH. Без сторонних зависимостей — только stdlib.
#
#   GET  /api/downloads            — статус, пресеты, свободное/total место на диске
#   POST /api/downloads            — {"preset": "ornith"} или {"repo": "org/repo", "file": "m.gguf"}
#   POST /api/downloads/cancel     — прервать загрузку и УДАЛИТЬ временный .part
#
# Авторизация: Bearer STRATA_API_TOKEN (как у основного сервера; пустое значение — без ключа).
# Порт: DOWNLOADER_PORT (по умолчанию 8091). Докачка резюмится по Range (файл .part),
# но отмена — это отказ от файла: .part удаляется (в т.ч. при ошибке места во время записи).
# =============================================================================
import hashlib
import importlib.util
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
# Load the adjacent module also when this file is imported by the offline tests.
_diag_spec = importlib.util.spec_from_file_location("restrata_diagnostic_jobs", os.path.join(os.path.dirname(__file__), "diagnostic_jobs.py"))
_diag_module = importlib.util.module_from_spec(_diag_spec)
_diag_spec.loader.exec_module(_diag_module)
DIAGNOSTICS = _diag_module.DiagnosticJobs()

MODELS_DIR = os.environ.get("MODELS_DIR", "/models")
PORT = int(os.environ.get("DOWNLOADER_PORT", "8091"))
# сервис внутренний: слушает только loopback контейнера, наружу идёт
# исключительно прокси /api/downloads на основном порту веба (8085)
HOST = os.environ.get("DOWNLOADER_HOST", "127.0.0.1")
TOKEN = os.environ.get("STRATA_API_TOKEN", "1234")
HF_TOKEN = os.environ.get("HF_TOKEN", "")
HF_BASE = os.environ.get("HF_BASE", "https://huggingface.co").rstrip("/")
STATE_PATH = os.environ.get("DOWNLOAD_STATE_PATH", os.path.join(MODELS_DIR, ".download-state.json"))
CHUNK = 1024 * 1024
# регистрация скачанной модели (см. _ensure_model_config): /work — конфиги strata-*.json,
# /data/packs — токенизаторы; пути как в entrypoint.sh
WORK_DIR = os.environ.get("WORK_DIR", "/work")
PACKS_DIR = os.environ.get("PACKS_DIR", "/data/packs")
TOKENIZER_TOOL = os.environ.get("TOKENIZER_TOOL", "/workspace/terminal/tools/strata_tokenizer.py")
NEMOTRON_CACHE_LOG = "/data/nvidia-nemotron-3.5-lightning-30b-a3b-q4_0.log"

# Пресеты — зеркало download-model.sh (repo/file/bytes/sha256/min_disk).
PRESETS = {
    # title/quant/ctx/speed/ru/purpose — факты из README («Проверенные модели») и INSTALL:
    # все пресеты 256/256 экспертов + MTP, контекст 128K (131072); speed — только
    # реально замеренный ориентир, пусто → «—» в таблице (не выдумываем).
    "ornith": {"repo": "mudler/Ornith-1.5-35B-A3B-APEX-MTP-GGUF",
               "file": "Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf",
               "bytes": 23718411808,
               "sha256": "2cedb760ebafb9f4943b4eac92628306110fc04eeea45dae2e1396aad626e691",
               "min_disk_gb": 25, "size": "23.7 GB", "note": "4-6 bit + MTP, по умолчанию",
               "base": "Qwen3.6-35B-A3B",
               "title": "Ornith-1.5 APEX-MTP-I Quality", "quant": "4–6 bit", "ctx": 131072,
               "speed": None, "ru": None, "mtp": True, "purpose": "universal"},
    "ornith-compact": {"repo": "mudler/Ornith-1.5-35B-A3B-APEX-MTP-GGUF",
                       "file": "Ornith-1.5-35B-A3B-APEX-MTP-I-Compact.gguf",
                       "bytes": 17437861408,
                       "sha256": "67e6cdff678e67180d3cd4eef55277277563319057de287b8855c4d1fbff4165",
                       "min_disk_gb": 19, "size": "17.4 GB", "note": "экономный по RAM",
                       "base": "Qwen3.6-35B-A3B",
                       "title": "Ornith-1.5 APEX-MTP-I Compact", "quant": "3–4 bit", "ctx": 131072,
                       "speed": None, "ru": None, "mtp": True, "purpose": "universal"},
    "nail": {"repo": "peculiar-ragdoll/Nail-Qwen3.6-35B-A3B-GGUF-MTP",
             "file": "Nail-Qwen3.6-35B-A3B-MTP-UD-Q4_K_XL.gguf",
             "bytes": None, "sha256": None,
             "min_disk_gb": 25, "size": "22.9 GB", "note": "родной Qwen3.6 + фикс шаблона",
             "base": "Qwen3.6-35B-A3B",
             "title": "Nail-Qwen3.6-35B-A3B-MTP", "quant": "Q4_K_XL", "ctx": 131072,
             "speed": None, "ru": "10/10", "mtp": True, "purpose": "multilingual"},
    "kat": {"repo": "gbuzhf/KAT-Coder-V2.5-Dev-APEX-MTP-GGUF",
            "file": "Kwaipilot_KAT-Coder-V2.5-Dev-APEX-MTP-I-Balanced.gguf",
            "bytes": None, "sha256": None,
            "min_disk_gb": 28, "size": "26.2 GB", "note": "RL-агент + MTP",
            "base": "Qwen3.6-35B-A3B",
            "title": "KAT-Coder-V2.5-Dev APEX-MTP", "quant": None, "ctx": 131072,
            "speed": None, "ru": "9/10", "mtp": True, "purpose": "coder-agent"},
    "tiel": {"repo": "peculiar-ragdoll/Tiel-Coder-35B-A3B-GGUF-MTP",
             "file": "Tiel-Coder-35B-A3B-MTP-UD-Q4_K_XL.gguf",
             "bytes": 22749880160,
             "sha256": "54f46c4ce544c225122b0f066c2336f10404be7bc53b0cc94d1dbbc5e826bdc1",
             "min_disk_gb": 25, "size": "22.7 GB", "note": "Sharp-шаблон + MTP",
             "base": "Ornith-1.5",
             "title": "Tiel-Coder-35B-A3B-MTP", "quant": "Q4_K_XL", "ctx": 131072,
             "speed": None, "ru": "7.5–8/10", "mtp": True, "purpose": "coder"},
    # — совместимость подтверждена по исходникам: engine/cmake/strata_poly.cmake (закреплённый
    # коммит 42e489d) компилирует gemma4/lfm2moe/flint/kolibri1 в strata-poly безусловно,
    # BACKENDS.md перечисляет их как модели strata-poly; bootstrap семейство-агностичен
    # (диспетчеризация по general.architecture). Замеров на gfx906 нет → speed/ru «—».
    "gemma4": {"repo": "andyjack/Huihui-gemma-4-26B-A4B-it-abliterated-GGUF",
               "file": "Huihui-gemma-4-26B-A4B-it-abliterated-Q4_K_M.gguf",
               "bytes": 16796011200, "sha256": "5a1dc9b8e5a1b5b9cd59acc6935c281c43b61f162756217a5f1916a6d62f0893",
               "min_disk_gb": 19, "size": "16.8 GB",
               "note": "Gemma4 abliterated (huihui-ai) — версия без отказов; черновик отдельным файлом (0.46 ГБ) — у нас без него",
               "base": "Gemma426B-A4B",
               "title": "Gemma 4 26B-A4B (abliterated)", "quant": "Q4_K_M", "ctx": 131072,
               "speed": None, "ru": None, "mtp": False, "purpose": "universal"},
    "medgemma2": {"repo": "ggml-org/medgemma-2-26B-A4B-it-GGUF",
                  "file": "medgemma-2-26B-A4B-it-Q6_K.gguf", "bytes": 23172478016,
                  "sha256": "5a524cf55b5e6af0c4536ce26bd8ba1963a71e8d3aa8e7fb96c4ffaef6d5d28f",
                  "min_disk_gb": 26, "size": "23.2 GB",
                  "note": "Экспериментально: Gemma 4 MoE; запуск, изображения и MI50 не проверены. Не для прямых клинических решений.",
                  "base": "MedGemma 2 26B-A4B", "title": "MedGemma 2 26B-A4B", "quant": "Q6_K",
                  "ctx": 8192, "speed": None, "ru": None, "mtp": False, "purpose": "medical"},
    "pplx": {"repo": "perplexity-ai/pplx-computer-qwen-3-8-27b-dflash2-gguf-20260826",
             "file": "qwen38-27b-Q4_K_M.gguf",
             "bytes": None, "sha256": None,
             "min_disk_gb": 20, "size": "16 GB",
             "note": "Perplexity PPLX 27B (Qwen3.8-27B dense, dflash2): движок пока не запускает arch qwen35 — для скачивания и проверки",
             "base": "Qwen3.8-27B (PPLX27B)", "title": "PPLX 27B", "quant": "Q4_K_M",
             "ctx": None, "speed": None, "ru": None, "mtp": None,
             "purpose": "universal"},
    # Isolated experimental prototype; real inference is not validated.
    "nemotron": {"repo": "ggml-org/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF",
                 "file": "NVIDIA-Nemotron-3.5-Lightning-30B-A3B-Q4_0.gguf",
                 "bytes": 18898091616,
                 "sha256": "b09a3de2c7459c63590e23f4ddc52670d12dc7c28fd834e71cb6c917423b133b",
                 "min_disk_gb": 21, "size": "18.9 GB",
                 "note": "Экспериментальный запуск: реальные веса и ответы не проверены; возможны ошибки и нехватка памяти.",
                 "base": "NVIDIA Nemotron 3.5 Lightning 30B-A3B", "title": "Nemotron 3.5 Lightning",
                 "quant": "Q4_0", "ctx": None, "speed": None, "ru": None,
                 "mtp": False, "purpose": "coder-agent", "download_only": False},
    "flint": {"repo": "Xylolabs/flint-v1.1-GGUF",
              "file": "flint-v1.1-Q4_K_M.gguf", "bytes": 24166841600,
              "sha256": "70450386fb01dc1e1ac857854b8e12b28ed416a41ace1fa476289a842e6dddfe",
              "min_disk_gb": 27, "size": "24.2 GB",
              "note": "Flint v1.1 для кодинга; запуск Q4_K_M на MI50 и русский не проверены",
              "base": "Flint 1.1 40B-A2.5B", "title": "Flint v1.1", "quant": "Q4_K_M",
              "ctx": None, "speed": None, "ru": None, "mtp": None, "purpose": "coder-agent"},
    "qwopus": {"repo": "mudler/Qwopus3.6-35B-A3B-v1-APEX-MTP-GGUF",
               "file": "Qwopus3.6-35B-A3B-v1-APEX-MTP-I-Balanced.gguf",
               "bytes": None, "sha256": None,
               "min_disk_gb": 28, "size": "26.1 GB",
               "note": "APEX I-Balanced + MTP-голова в файле",
               "base": "Qwen3.6-35B-A3B",
               "title": "Qwopus3.6 APEX-MTP I-Balanced", "quant": "4 bit", "ctx": 131072,
               "speed": None, "ru": None, "mtp": True, "purpose": "universal"},
    "leanqwen": {"repo": "headroomlabs/LeanQwen-35B-A3B-GGUF",
                 "file": "LeanQwen-35B-A3B-Q4_K_M.gguf",
                 "bytes": 36107027744,
                 "sha256": "ff21b58a1aa1c375bbf9a564a4800023114d8d0b3728af99925a241ef9832ca4",
                 "min_disk_gb": 39, "size": "36.1 GB",
                 "note": "Экспериментально: Qwen4 требует нового движка; русский и MI50 не проверены",
                 "base": "Qwen4-35B-A3B", "title": "LeanQwen 35B A3B", "quant": "Q4_K_M",
                 "ctx": None, "speed": None, "ru": None, "mtp": None, "purpose": "coder-agent"},
    "granite4": {"repo": "unsloth/granite-4.0-h-small-GGUF",
                 "file": "granite-4.0-h-small-Q4_K_M.gguf", "bytes": 19571977120,
                 "sha256": "b61f1ad43e8ce9af0fa68251a4c6df6ee633ec377c0b7601d9123f31d2b7fce5",
                 "min_disk_gb": 22, "size": "19.6 GB",
                 "note": "Экспериментально: запуск проверен на MI50; контекст 8192, без MTP. Переключение моделей требует проверки.",
                 "base": "Granite 4.0 H Small", "title": "Granite 4.0 H Small", "quant": "Q4_K_M",
                 "ctx": 8192, "speed": None, "ru": None, "mtp": False, "purpose": "universal"},
    "inkling-codingagent-q4": {
        "repo": "Private-AI-US/Inkling-2-Mini-Abliterated-ShortThink-V2-CodingAgent-GGUF",
        "file": "Inkling-2-Mini-Abliterated-ShortThink-V2.1-CodingAgent-UD-Q4_K_XL.gguf",
        "bytes": 17629759456,
        "sha256": "b4ac7c6bd290354b46f5da20f18deab305b95d345f35b741463d6b85e60252ed",
        "min_disk_gb": 19, "size": "17.63 GB",
        "note": "Агентский файнтюн для OpenCode, без отдельной LoRA. Пользователь подтвердил работу. Для весов 17.63 ГБ на GPU с 16 ГБ понадобится системная RAM.",
        "base": "Inkling-2-Mini", "title": "Inkling 2 Mini V2.1 CodingAgent (experimental)",
        "quant": "UD-Q4_K_XL (NVFP4)", "ctx": None, "speed": None, "ru": None,
        "mtp": False, "purpose": "coder-agent", "download_only": False},
    "inkling": {"repo": "ggml-org/Inkling-2-Mini-GGUF",
                "file": "Inkling-2-Mini-IQ4_NL.gguf",
                "bytes": None,
                "sha256": "cbdf3fa9dc50a4124977980f37da4f1fa764b0cfe800d275cd43d26ce2a81af4",
                "min_disk_gb": 19, "size": "17.6 GB",
                "note": "looped-MoE Thinking Machines; запуск на gfx906 требует проверки",
                "base": "Inkling-2-Mini",
                "title": "Inkling 2 Mini", "quant": "IQ4_NL", "ctx": 1048576,
                "speed": None, "ru": None, "mtp": False, "purpose": "universal"},
}

# Pinned upstream vision projectors. The destination is family-specific: many
# repositories call different, incompatible files mmproj-F16.gguf.
VISION_PROJECTORS = {
    # Experimental pairing: the base Qwen4 vision tower, not a LeanQwen release.
    "leanqwen": ("unsloth/Qwen4-35B-A3B-GGUF", "mmproj-BF16.gguf", 902822144, "db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e"),
    "inkling": ("unsloth/Inkling-2-Mini-GGUF", "mmproj-F16.gguf", 639348160, "3bff75ffeb2d6e0371ba7bd42e30d26a7d98aea681fa44b03b5a20891cfa2c5f"),
    "medgemma2": ("ggml-org/medgemma-2-26B-A4B-it-GGUF", "mmproj-medgemma-2-26B-A4B-it-BF16.gguf", 1194828000, "f773d51c2cfb97e63503b08d4d4854eb0391c46f393ef9bff2faa35b56ffbe8b"),
    "gemma4": ("andyjack/Huihui-gemma-4-26B-A4B-it-abliterated-GGUF", "mmproj-BF16.gguf", 1194828320, "e8c4e3fff73b2ecd5435e327a2d9a915cb3ab0c27dc8f100daae5ff6b36a8563"),
    "ornith": ("mudler/Ornith-1.5-35B-A3B-APEX-MTP-GGUF", "mmproj.gguf", 899283200, "e277123529451fbcff6d880ad5bd7ada999f9d5e6339ba3639d06c5cef4763b1"),
    "qwen36": ("unsloth/Qwen3.6-35B-A3B-MTP-GGUF", "mmproj-F16.gguf", 899283584, "71f3cbc1f7cc0f30d09d41cfa924c0060827ebc33bf15ace7e86661e856f0160"),
    "tiel": ("peculiar-ragdoll/Tiel-Coder-35B-A3B-GGUF-MTP", "mmproj-BF16.gguf", 902822016, "d9ce31026d1cb1f3f8d5152e2e2a014d9d2b302b6c93a7dc07bb0a0487f52837"),
    "minicpmv": ("openbmb/MiniCPM-V-4.7-35B-A3B-gguf", "mmproj-model-f16.gguf", 1119575840, "bff3b688e14c300eca273092c37c50a0ddfcc2054e079af1a0480edeed5d20f1"),
    "groot": ("bartowski/GrootTeam_Groot-19B-A3B-261023-GGUF", "mmproj-GrootTeam_Groot-19B-A3B-261023-bf16.gguf", 902822208, "0140cef0473d63595a030c68b75b2c8d110bb623bb12ae5993c0cfdfb2d2b0a7"),
}
VISION_PROJECTORS["ornith-mini"] = VISION_PROJECTORS["ornith-compact"] = VISION_PROJECTORS["ornith"]


def _vision_path(preset):
    # Model names, rather than upstream filenames, prevent collisions.
    family = "ornith" if preset.startswith("ornith") else preset
    return os.path.join(MODELS_DIR, "mmproj-restrata-" + family + ".gguf")


def _attach_vision(preset, projector):
    """Attach only to matching exact GGUF configs; never replace a custom reader."""
    model = os.path.join(MODELS_DIR, PRESETS[preset]["file"])
    _ensure_model_config(model, PRESETS[preset].get("title"))
    updated = 0
    with CONFIG_LOCK:
        for path in glob.glob(os.path.join(WORK_DIR, "strata-*.json")):
            try:
                with open(path, encoding="utf-8-sig") as f:
                    cfg = json.load(f)
                args = cfg.get("args") or []
                model_arg = next((a.split("=", 1)[1] for a in args
                                  if isinstance(a, str) and a.startswith("--model=")), None)
                if model_arg is None:
                    model_arg = args[args.index("--model") + 1]
                if not isinstance(model_arg, str):
                    continue
                candidate = os.path.abspath(os.path.join(cfg.get("cwd") or "/workspace/terminal", model_arg))
            except (OSError, ValueError, IndexError, TypeError, AttributeError):
                continue
            if candidate != os.path.abspath(model):
                continue
            vision = {"exe": "/usr/local/bin/strata-vision", "model": model,
                      "mmproj": projector, "gpu": False, "max_tokens": 300}
            if cfg.get("vision") and cfg["vision"] != vision:
                continue  # Preserve the user's existing reader and settings.
            cfg["vision"] = vision
            tmp = path + ".vision.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
            updated += 1
    if not updated:
        raise RuntimeError("не найден подходящий конфиг модели или уже настроен другой vision; настройки не изменены")


LOCK = threading.Lock()
CONFIG_LOCK = threading.Lock()   # ensure-конфигов (GET poll может гоняться с качалкой)
JOB = None            # текущая загрузка (dict) или None
HISTORY = []          # последние завершённые
CANCEL = threading.Event()
_TOK_TRIED: dict = {}  # путь токенизатора → время последней попытки
_TOK_RUNNING: set = set()


def _slug_of(fname: str) -> str:
    """Идентификатор модели — тем же правилом, что entrypoint.sh (discover() ищет по нему)."""
    stem = os.path.splitext(os.path.basename(fname))[0].lower()
    slug = re.sub(r"-00001-of-\d{5}\Z", "", stem)
    return re.sub(r"[^a-z0-9._-]+", "-", slug).strip("-") or "model"


def _extract_tokenizer(dest: str, out_dir: str) -> None:
    """Extract in a private pack, then publish vocab last (the completeness marker)."""
    try:
        if not os.path.isfile(TOKENIZER_TOOL):
            raise FileNotFoundError(f"инструмент токенизатора не найден: {TOKENIZER_TOOL}")
        parent = os.path.dirname(os.path.abspath(out_dir))
        os.makedirs(parent, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".tokenizer-", dir=parent) as tmp:
            result = subprocess.run(
                [sys.executable, TOKENIZER_TOOL, "--gguf", dest, "--out", tmp],
                check=False, capture_output=True, text=True, timeout=300)
            if result.returncode:
                detail = (result.stderr or result.stdout or "нет вывода")[-1500:].strip()
                raise RuntimeError(f"код {result.returncode}: {detail}")
            generated = os.path.join(tmp, "tokenizer")
            if not os.path.isfile(os.path.join(generated, "vocab.json")):
                raise RuntimeError("инструмент завершился без tokenizer/vocab.json")
            os.makedirs(out_dir, exist_ok=True)
            names = os.listdir(generated)
            for name in sorted(names, key=lambda n: n == "vocab.json"):
                src, target = os.path.join(generated, name), os.path.join(out_dir, name)
                if os.path.isfile(src):
                    os.replace(src, target)
            print(f"[downloader] токенизатор извлечён: {out_dir}", flush=True)
    except Exception as e:  # noqa: BLE001 — ошибка видна в docker logs, повтор позже
        print(f"[downloader] токенизатор не извлечён ({os.path.basename(dest)}): {e}", flush=True)
    finally:
        with CONFIG_LOCK:
            _TOK_RUNNING.discard(out_dir)


def _ensure_model_config(dest: str, display: str | None = None) -> None:
    """Register GGUF once; retry missing tokenizer even for an existing config."""
    # Never manufacture an executable config for a download-only artifact,
    # including a custom download of the same filename or later polling.
    if any(p.get("download_only") and p.get("file") == os.path.basename(dest) for p in PRESETS.values()):
        return
    slug = _slug_of(dest)
    cfg_path = os.path.join(WORK_DIR, f"strata-{slug}.json")
    with CONFIG_LOCK:
        try:
            if os.path.isfile(cfg_path):
                with open(cfg_path, encoding="utf-8-sig") as f:
                    cfg = json.load(f)
                # Migrate only the exact experimental defaults created by the
                # previous image; never override a user's customized context.
                old_args = ["--model", dest, "--max-context", "512", "--vram-reserve-mib", "1536",
                            "--conversation-cache-mib", "0", "--kv", "fp16", "--window", "1",
                            "--no-draft", "--no-graphs", "--prompt-batch", "1"]
                if (os.path.basename(dest) == PRESETS["nemotron"]["file"] and
                    cfg.get("exe") == "/usr/local/bin/strata-poly" and cfg.get("args") == old_args and
                    cfg.get("env") == {"STRATA_ROUTE_TAIL_SKIP": "0", "RESTRATA_EXPERIMENTAL_NEMOTRON": "1"}):
                    cfg["args"][3] = "8192"
                    tmp = cfg_path + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(cfg, f, ensure_ascii=False, indent=2)
                    os.replace(tmp, cfg_path)
                    print(f"[downloader] Nemotron default context updated to 8192: {cfg_path}", flush=True)
            else:
                # Each experimental architecture gets conservative independent
                # settings instead of inheriting another model's 128K/tuning flags.
                safe_files = {PRESETS[name]["file"]: name for name in ("leanqwen", "flint", "gemma4", "medgemma2", "pplx", "granite4", "nemotron", "inkling-codingagent-q4")}
                safe_model = safe_files.get(os.path.basename(dest))
                if safe_model:
                    cfg = {"exe": "/usr/local/bin/strata-poly", "backend": "hip",
                           "cwd": "/workspace/terminal", "lib_dirs": ["/opt/rocm/lib"],
                           "host": "0.0.0.0", "port": int(os.environ.get("STRATA_PORT", "8085")),
                           "args": ["--model", dest, "--max-context", "131072" if safe_model == "gemma4" else "8192",
                                    "--vram-reserve-mib", "1536", "--conversation-cache-mib", "0",
                                    "--kv", "fp16" if safe_model in ("gemma4", "medgemma2", "pplx", "granite4", "nemotron") else "q8_0"],
                           "env": {"STRATA_ROUTE_TAIL_SKIP": "0"}}
                    if safe_model == "inkling-codingagent-q4":
                        cfg["args"] += ["--no-draft"]
                    if safe_model == "nemotron":
                        cfg["args"] += ["--window", "1", "--no-draft", "--no-graphs", "--prompt-batch", "1"]
                        cfg["env"]["RESTRATA_EXPERIMENTAL_NEMOTRON"] = "1"
                    if safe_model == "granite4":
                        cfg["args"] += ["--window", "1", "--no-draft"]
                        cfg["env"]["RESTRATA_EXPERIMENTAL_GRANITE"] = "1"
                else:
                    cands = [p for p in glob.glob(os.path.join(WORK_DIR, "strata-*.json"))
                             if p != cfg_path]
                    if not cands:
                        print(f"[downloader] шаблон конфига не найден в {WORK_DIR} — "
                              f"{os.path.basename(dest)} не зарегистрирована", flush=True)
                        return
                    cands.sort(key=lambda p: os.path.getmtime(p), reverse=True)
                    with open(cands[0], encoding="utf-8-sig") as f:
                        cfg = json.load(f)
                    cfg.pop("vision", None)  # Never inherit another model's projector.
                args = [str(a) for a in cfg.get("args", [])]
                for i, a in enumerate(args):
                    if a == "--model" and i + 1 < len(args):
                        args[i + 1] = dest
                        break
                else:
                    args = ["--model", dest, *args]
                for i, a in enumerate(args):
                    if a == "--expert-profile" and i + 1 < len(args):
                        args[i + 1] = os.path.join(PACKS_DIR, slug, "expert-profile.txt")
                cfg["args"] = args
                cfg["model_name"] = slug
                cfg["display_name"] = display or os.path.splitext(os.path.basename(dest))[0]
                cfg["tokenizer"] = os.path.join(PACKS_DIR, slug, "tokenizer")
                cfg["log"] = f"/data/{slug}.log"
                tmp = cfg_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
                os.replace(tmp, cfg_path)
                print(f"[downloader] зарегистрирована модель: {cfg_path}", flush=True)
            out_dir = cfg.get("tokenizer")
            if not isinstance(out_dir, str) or not out_dir:
                print(f"[downloader] не задан tokenizer в {cfg_path}", flush=True)
                return
            if os.path.isfile(os.path.join(out_dir, "vocab.json")):
                return
            now = time.monotonic()
            if out_dir in _TOK_RUNNING or now - _TOK_TRIED.get(out_dir, float("-inf")) < 60:
                return
            _TOK_TRIED[out_dir] = now
            _TOK_RUNNING.add(out_dir)
            threading.Thread(target=_extract_tokenizer, args=(dest, out_dir), daemon=True).start()
        except Exception as e:  # noqa: BLE001 — сервис не должен умирать
            print(f"[downloader] конфиг не обработан для {dest}: {e}", flush=True)


def _ensure_present_configs() -> None:
    """Для всех скачанных пресетов без конфига — создать (покрывает файлы, лежащие
    до этого фикса; вызывается из _snapshot перед замком — быстрый isfile-путь)."""
    for v in PRESETS.values():
        f = v.get("file") or ""
        if f:
            dest = os.path.join(MODELS_DIR, f)
            if os.path.isfile(dest):
                _ensure_model_config(dest, v.get("title"))


def _save_state():
    try:
        with open(STATE_PATH + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"job": JOB, "history": HISTORY[-5:]}, f, ensure_ascii=False)
        os.replace(STATE_PATH + ".tmp", STATE_PATH)
    except OSError:
        pass


def _remove_part(part):
    """Временный файл отменённой/прерванной загрузки — на диск не тащим."""
    if not part:
        return
    try:
        os.remove(part)
    except OSError:
        pass


def _snapshot():
    _ensure_present_configs()   # скачанное без конфига — регистрируем для списка моделей
    with LOCK:
        du = shutil.disk_usage(MODELS_DIR)
        return {
            "busy": JOB is not None and JOB.get("state") == "downloading",
            "job": dict(JOB) if JOB else None,
            "history": list(HISTORY[-5:]),
            # exists — файл уже лежит в каталоге (бейдж «скачана» в таблице пресетов)
            "presets": {k: {**v, "exists": os.path.isfile(os.path.join(MODELS_DIR, v.get("file") or "")),
                             "projector": ({"bytes": VISION_PROJECTORS[k][2],
                                            "exists": os.path.isfile(_vision_path(k)),
                                            "experimental": k == "leanqwen"}
                                           if k in VISION_PROJECTORS else None)}
                        for k, v in PRESETS.items()},
            "models_dir": MODELS_DIR,
            "disk_free_gb": round(du.free / 1e9, 1),
            "disk_total_gb": round(du.total / 1e9, 1),
        }


def _finish_job(state, error=None):
    global JOB
    with LOCK:
        if JOB:
            JOB["state"] = state
            if error:
                JOB["error"] = error
            JOB["updated"] = time.time()
            HISTORY.append({k: JOB.get(k) for k in
                            ("preset", "repo", "file", "state", "error", "bytes_total", "started")})
            del HISTORY[:-5]
        _save_state()
    # короткая пауза, чтобы веб успел показать финал, затем освободить слот;
    # по job_id — чтобы таймер прошлого job не убил состояние нового
    threading.Timer(15.0, _clear_job, args=(JOB.get("job_id"),)).start()


def _clear_job(job_id):
    global JOB
    with LOCK:
        if JOB is not None and JOB.get("job_id") == job_id:
            JOB = None
            _save_state()


def download_job(spec):
    global JOB
    part = None
    try:
        repo = spec["repo"].strip().strip("/")
        fname = os.path.basename(spec["file"].strip())
        if not repo or "/" not in repo or not fname:
            _finish_job("error", "bad repo/file")
            return
        total_hint = spec.get("bytes")
        url = f"{HF_BASE}/{repo}/resolve/main/{urllib.request.quote(fname)}"
        dest = _vision_path(spec["projector"]) if spec.get("projector") else os.path.join(MODELS_DIR, fname)
        part = dest + ".part"
        sha = spec.get("sha256")

        # Another size of the same family may already have downloaded it.
        # Verify the existing file before attaching it to any config.
        if spec.get("projector") and os.path.isfile(dest):
            with LOCK:
                if JOB:
                    JOB.update({"state": "checking", "phase": "checking"})
                    _save_state()
            h = hashlib.sha256()
            with open(dest, "rb") as existing:
                while True:
                    if CANCEL.is_set():
                        _finish_job("cancelled")
                        return
                    chunk = existing.read(CHUNK)
                    if not chunk:
                        break
                    h.update(chunk)
            if os.path.getsize(dest) != total_hint or h.hexdigest() != sha:
                raise RuntimeError("уже существующий mmproj не прошёл проверку SHA-256; удалите его вручную")
            _attach_vision(spec["projector"], dest)
            _finish_job("finished")
            return

        # свободное место
        need = (total_hint or 0) / 1e9 + 2.0
        free = shutil.disk_usage(MODELS_DIR).free / 1e9
        if free < max(need, float(spec.get("min_disk_gb", 20))):
            _finish_job("error", f" мало места: свободно {free:.1f} ГБ, нужно ≥{max(need, float(spec.get('min_disk_gb', 20))):.0f} ГБ")
            return

        with LOCK:
            if JOB:
                JOB.update({"url": url, "dest": dest, "state": "downloading", "error": None,
                            "bytes_done": 0, "bytes_total": total_hint or 0, "pct": 0.0,
                            "speed_mibs": 0.0, "eta_s": None, "phase": "download"})
                _save_state()

        done = os.path.getsize(part) if os.path.exists(part) else 0
        req = urllib.request.Request(url)
        if HF_TOKEN:
            req.add_header("Authorization", "Bearer " + HF_TOKEN)
        if done > 0:
            req.add_header("Range", f"bytes={done}-")
        try:
            resp = urllib.request.urlopen(req, timeout=60)
        except urllib.error.HTTPError as e:
            _finish_job("error", f"HTTP {e.code} от Hugging Face")
            return

        supports_range = (resp.status == 206)
        if not supports_range:
            done = 0
            mode = "wb"
        else:
            mode = "ab"
        clen = resp.headers.get("Content-Length")
        total = (int(clen) + done) if (supports_range and clen) else (int(clen) if clen else (total_hint or 0))

        started = time.time()
        last_t = started
        last_b = done
        last_disk = started
        speed = 0.0
        h = hashlib.sha256()
        resumed = supports_range and done > 0      # докачка: hash посчитаем целиком в checking
        with open(part, mode) as f, resp:
            while True:
                if CANCEL.is_set():
                    _remove_part(part)             # отмена: временный файл не оставляем
                    _finish_job("cancelled")
                    return
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if sha and not resumed:
                    h.update(chunk)
                now = time.time()
                if now - last_t >= 0.5:
                    inst = (done - last_b) / max(now - last_t, 1e-6)
                    speed = inst if speed == 0 else speed * 0.6 + inst * 0.4
                    last_t, last_b = now, done
                    with LOCK:
                        if JOB:
                            JOB["bytes_done"] = done
                            JOB["bytes_total"] = total or total_hint or 0
                            JOB["pct"] = round(100.0 * done / max(total or total_hint or 1, 1), 1)
                            JOB["speed_mibs"] = round(speed / 1048576, 1)
                            JOB["eta_s"] = int((total - done) / speed) if (speed > 0 and total > done) else None
                            JOB["updated"] = now
                            _save_state()
                if now - last_disk >= 5.0:         # место проверяем и по ходу: не дописывать
                    last_disk = now                # мусор, когда диск забит под завязку
                    free_b = shutil.disk_usage(MODELS_DIR).free
                    if free_b < 1024 ** 3:
                        _finish_job("error", f"место на диске закончилось (свободно {free_b / 1e9:.1f} ГБ)")
                        return
        if supports_range and sha:
            # докачивали — считаем хеш по готовому файлу (фаза "проверка")
            with LOCK:
                if JOB:
                    JOB["phase"], JOB["state"] = "checking", "checking"
            h = hashlib.sha256()
            with open(part, "rb") as f:
                while True:
                    if CANCEL.is_set():             # отмена во время проверки хеша — тоже чистим
                        _remove_part(part)
                        _finish_job("cancelled")
                        return
                    b = f.read(CHUNK)
                    if not b:
                        break
                    h.update(b)
        if sha and h.hexdigest() != sha:
            try:
                os.remove(part)
            except OSError:
                pass
            _finish_job("error", "SHA-256 не совпал — файл удалён, попробуйте ещё раз")
            return
        os.replace(part, dest)
        # A projector is never registered as an independent language model.
        if spec.get("projector"):
            _attach_vision(spec["projector"], dest)
        else:
            _ensure_model_config(dest, PRESETS.get(spec.get("preset") or "", {}).get("title"))
        _finish_job("finished")
    except Exception as e:                                   # noqa: BLE001 — сервис не должен умирать
        if CANCEL.is_set():                                  # отмена, пока read/timer бросил исключение
            _remove_part(part)
            _finish_job("cancelled")
            return
        _finish_job("error", str(e))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _authed(self):
        if not TOKEN:
            return True
        h = self.headers.get("Authorization", "")
        return h == "Bearer " + TOKEN

    def log_message(self, fmt, *args):
        print("[downloader] " + fmt % args, flush=True)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self._cors()
        self.end_headers()

    @staticmethod
    def _nemotron_cache_snapshot():
        # Only fixed-format engine counters from the preset's fixed log path;
        # never expose arbitrary model output or a client-selected filename.
        try:
            with open(NEMOTRON_CACHE_LOG, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell()-65536))
                lines = f.read(65536).decode("utf-8", errors="replace").splitlines()
        except OSError:
            return {"available": False, "note": "default Nemotron engine log unavailable"}
        pattern = re.compile(r"\[nemotron\] cache_stats tokens=(\d+) hits=(\d+) misses=(\d+) shared_hits=(\d+) shared_misses=(\d+) uploaded_bytes=(\d+)")
        latest = None
        for line in lines:
            match = pattern.fullmatch(line)
            if match:
                latest = dict(zip(("tokens", "hits", "misses", "shared_hits", "shared_misses", "uploaded_bytes"),
                                  (int(x) for x in match.groups())))
        if latest is None:
            return {"available": False, "note": "no counters in log tail; written every 16 completed tokens"}
        return {"available": True, "cumulative": latest,
                "note": "log snapshot may be stale; counts include prefill and decode since engine load"}

    def do_GET(self):
        if not self._authed():
            self._json(401, {"error": {"message": "нужен API-ключ"}})
            return
        if self.path.split("?")[0] == "/api/downloads/diagnostics/nemotron-cache":
            self._json(200, self._nemotron_cache_snapshot())
            return
        if self.path.split("?")[0] == "/api/downloads/diagnostics":
            self._json(200, DIAGNOSTICS.snapshot())
            return
        if self.path.split("?")[0] == "/api/downloads":
            self._json(200, _snapshot())
            return
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        global JOB
        if not self._authed():
            self._json(401, {"error": {"message": "нужен API-ключ"}})
            return
        path = self.path.split("?")[0]
        try:
            length = int(self.headers.get("Content-Length", "0"))
            spec = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._json(400, {"error": {"message": "bad JSON"}})
            return
        if path in ("/api/downloads/diagnostics", "/api/downloads/diagnostics/cancel"):
            if spec != {}:
                self._json(400, {"error": {"message": "diagnostics accepts no parameters"}})
                return
            ok = DIAGNOSTICS.stop() if path.endswith("/cancel") else DIAGNOSTICS.start()
            self._json(200 if ok else 409, DIAGNOSTICS.snapshot())
            return
        if path == "/api/downloads/cancel":
            with LOCK:
                if JOB and JOB.get("state") in ("downloading", "checking"):
                    CANCEL.set()
                    self._json(200, {"cancelled": True})
                else:
                    self._json(409, {"error": {"message": "нет активной загрузки"}})
            return
        if path != "/api/downloads":
            self._json(404, {"error": {"message": "not found"}})
            return
        with LOCK:
            if JOB and JOB.get("state") in ("downloading", "checking"):
                self._json(409, {"error": {"message": "загрузка уже идёт — сначала отмените"}})
                return
            preset = spec.get("preset")
            projector = spec.get("projector")
            if projector:
                if projector not in VISION_PROJECTORS or projector not in PRESETS:
                    self._json(400, {"error": {"message": "неизвестный проектор"}})
                    return
                p = PRESETS[projector]
                if not os.path.isfile(os.path.join(MODELS_DIR, p["file"])):
                    self._json(400, {"error": {"message": "сначала скачайте модель"}})
                    return
                repo, name, size, sha = VISION_PROJECTORS[projector]
                run = {"preset": None, "projector": projector, "repo": repo, "file": name,
                       "bytes": size, "sha256": sha, "min_disk_gb": 0}
            elif preset:
                p = PRESETS.get(preset)
                if not p:
                    self._json(400, {"error": {"message": f"неизвестный пресет '{preset}'"}})
                    return
                run = {"preset": preset, "repo": p["repo"], "file": p["file"],
                       "bytes": p.get("bytes"), "sha256": p.get("sha256"),
                       "min_disk_gb": p.get("min_disk_gb", 20)}
            elif spec.get("repo") and spec.get("file"):
                run = {"preset": None, "repo": str(spec["repo"]), "file": str(spec["file"]),
                       "bytes": spec.get("bytes"), "sha256": None, "min_disk_gb": 20}
            else:
                self._json(400, {"error": {"message": "нужен preset или repo+file"}})
                return
            # проверка свободного места ДО старта: 507 сразу, без слота и мусора в очереди
            reused = run.get("projector") and os.path.isfile(_vision_path(run["projector"]))
            need_gb = 0 if reused else max((run.get("bytes") or 0) / 1e9 + 2.0, float(run.get("min_disk_gb", 20)))
            free_gb = shutil.disk_usage(MODELS_DIR).free / 1e9
            if free_gb < need_gb:
                self._json(507, {"error": {"message":
                    f"мало места: свободно {free_gb:.1f} ГБ, нужно ≥{need_gb:.0f} ГБ"}})
                return
            JOB = {"job_id": time.time(), "state": "downloading", "phase": "download", "started": time.time(),
                   "bytes_done": 0, "bytes_total": run.get("bytes") or 0, "pct": 0.0,
                   "speed_mibs": 0.0, "eta_s": None, **run}
            _save_state()
        CANCEL.clear()
        threading.Thread(target=download_job, args=(run,), daemon=True).start()
        self._json(202, {"started": True, "job": dict(JOB)})


if __name__ == "__main__":
    os.makedirs(MODELS_DIR, exist_ok=True)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"[downloader] listening on {HOST}:{PORT}, models={MODELS_DIR}, auth={'on' if TOKEN else 'off'}", flush=True)
    srv.serve_forever()
