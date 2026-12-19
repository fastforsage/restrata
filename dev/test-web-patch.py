#!/usr/bin/env python3
# Интеграционный тест scripts/patch-native-web.py на фикстуре index.html + locales.
# Проверяет: overlay-ключи во всех 10 локалях, restrata-i18n.js (валидный JS), инжект до app.js.
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parent.parent
import importlib.util  # noqa: E402
sys.path.insert(0, str(REPO / "scripts"))  # patch-native-web.py импортирует web_i18n_data из своего каталога
_spec = importlib.util.spec_from_file_location("patch_native_web", REPO / "scripts" / "patch-native-web.py")
P = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P)

LOCALES = ["en", "de", "fr", "es", "ja", "ko", "pt", "ru", "zh", "he"]

INDEX = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>PolyStrata</title>
<script src="web/i18n.js"></script>
<script src="web/app.js" defer></script>
</head>
<body>
<header><a class="st-header__brand" href="https://example.com"><svg></svg><span>PolyStrata</span></a></header>
<nav><button class="st-tab"><span>Monitor</span></button><button class="st-tab"><span>Requests</span></button><button class="st-tab" role="tab" id="tab-btn-settings" aria-controls="view-settings" aria-selected="false" data-tab="settings"><span data-i18n="tab.settings">Settings</span></button></nav>
<main>
    <section class="view view--requests">
      <div><span>Requests</span></div>
    </section>
    <!-- ============================ Experts ============================ -->
  <!-- ============================ About ============================ -->
  <section class="view view--about">
    <div class="about">
      <div class="st-card">
        <span class="card-title">Model and engine</span>
        <dl class="facts" id="facts-engine"></dl>
      </div>
      <div class="st-card">
        <span class="card-title">This PC</span>
        <dl class="facts" id="facts-hw"></dl>
      </div>
      <div class="st-card">
        <span class="card-title">Connect your tools</span>
        <p class="muted">Any OpenAI- or Anthropic-compatible client works with these addresses.</p>
        <dl class="facts" id="facts-api"></dl>
      </div>
      <div class="st-card">
        <span class="card-title">Settings</span>
        <div class="st-field">
          <label class="st-label" for="api-key">API key <output>only if the server was started with one</output></label>
          <input class="st-input" id="api-key" type="password" autocomplete="off" placeholder="Not needed">
        </div>
        <div class="st-field">
          <label class="st-label" for="lang"><span data-i18n="settings.language">Language</span></label>
          <select class="st-input" id="lang"></select>
        </div>
        <div class="toggle-row"><span>Dark theme</span>
          <button class="st-toggle" id="dark-toggle" role="switch" aria-checked="false" aria-label="Dark theme"></button></div>
        <p class="muted small">Settings and the key are kept in this browser only.</p>
      </div>
      <div class="st-card cfg-card" id="cfg-card" hidden>
        <div class="req-head"><span class="card-title">Model settings</span><span class="muted small" id="cfg-file"></span></div>
        <p class="muted small">Kept in the model's run config for every client. An empty field is the default.</p>
        <div class="cfg-actions"><button class="st-btn st-btn--primary" id="cfg-save" type="button">Save</button></div>
      </div>
    </div>
  </section>
</main>
</body>
</html>
"""


def build_web(root: pathlib.Path) -> None:
    web = root / "web"
    web.mkdir(parents=True)
    (web / "index.html").write_text(INDEX, encoding="utf-8")
    loc = web / "locales"
    loc.mkdir()
    for code in LOCALES:
        data = {"header.title": "PolyStrata", "cfg.hint": "Edit the model config"}
        if code != "en":
            data["header.title"] = {"de": "PolyStrata", "ru": "PolyStrata"}.get(code, "PolyStrata")
        (loc / f"{code}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (web / "app.js").write_text(
        'function renderAbout(eng, hw, st) {\n'
        '  facts($("facts-engine"), [\n'
        '    ["Model", eng.model],\n'
        '    ["GPU", st.gpu_name ? st.gpu_name : "not readable"],\n'
        '  ]);\n'
        '}\n'
        'const opts = k.kind === "bool" ? [["true", "on"], ["false", "off"]] : k.choices.map((x) => [x, x]);\n'
        'if (!Object.keys(set).length) { $("cfg-msg").textContent = "Nothing changed."; return; }\n'
        '      ? `Saved (${b.changed.join(", ")}); the earlier file is ${b.file}.bak. Start the model again to use it.` : "Nothing changed.";\n'
        'toast("error", "Not saved", String(e.message || e), 6000);\n'
        'function showTab(tab) {\n'
        '  if (tab === "about") loadConfig();\n'
        '}\n', encoding="utf-8")


def main() -> int:
    bad = 0
    root = pathlib.Path(tempfile.mkdtemp(prefix="webpatch-"))
    web = root / "web"
    build_web(root)
    P.patch(web, REPO)

    # 1) локали: overlay-ключи на всех 10 языках
    for code in LOCALES:
        data = json.loads((web / "locales" / f"{code}.json").read_text(encoding="utf-8"))
        def flat(node, prefix=""):
            out = {}
            for k, v in node.items():
                if isinstance(v, dict): out.update(flat(v, f"{prefix}{k}."))
                else: out[f"{prefix}{k}"] = v
            return out
        f = flat(data)
        ov = P.LOCALE_OVERLAY.get(code, {})
        for key in ("tab.settings", "tab.requests", "tab.about", "about.thanks.title", "about.thanks.text"):
            want = ov.get(key) or (P.LOCALE_DEFAULTS[key][0] if code == "ru" else P.LOCALE_DEFAULTS[key][1])
            if f.get(key) != want:
                print(f"✗ {code}.json: {key} = {f.get(key)!r}, ожидалось {want!r}")
                bad += 1
    print("✓ локали: overlay-ключи на всех 10 языках" if bad == 0 else "")

    # 2) restrata-i18n.js: валидный JS, содержит все 20 ключей и 10 языков
    js = (web / "restrata-i18n.js").read_text(encoding="utf-8")
    if "CFG_HELP" not in js or "cfgHelp" not in js:
        print("✗ restrata-i18n.js: нет CFG_HELP/cfgHelp"); bad += 1
    missing_langs = [l for l in LOCALES if f'"{l}": [' not in js and f'"{l}": [' not in js]
    for l in LOCALES:
        if f'"{l}": [' not in js:
            print(f"✗ restrata-i18n.js: нет языка {l}"); bad += 1
    for k in P.KEYS:
        if f'"{k}"' not in js:
            print(f"✗ restrata-i18n.js: нет ключа {k}"); bad += 1
    r = subprocess.run(["node", "--check", str(web / "restrata-i18n.js")], capture_output=True, text=True)
    if r.returncode != 0:
        print("✗ restrata-i18n.js не парсится:", r.stderr[:300]); bad += 1
    else:
        print("✓ restrata-i18n.js: 10 языков × 20 ключей, node --check ok")

    # 3) тег restrata-i18n.js раньше app.js
    html = (web / "index.html").read_text(encoding="utf-8")
    i = html.find('src="web/restrata-i18n.js"'); a = html.find('src="web/app.js"')
    if not (0 < i < a):
        print("✗ restrata-i18n.js должен загружаться до app.js"); bad += 1
    else:
        print("✓ index.html: restrata-i18n.js до app.js")

    # 4) благодарность: data-i18n, без ссылок
    if 'data-i18n="about.thanks.title"' not in html or "<a " in html.split("about.thanks.text")[1][:200]:
        print("✗ благодарность: нет data-i18n или осталась ссылка"); bad += 1
    else:
        print("✓ благодарность: data-i18n + без ссылок")

    # 5) брендинг
    if f"<title>{P.BRAND}</title>" not in html:
        print("✗ заголовок не заменён"); bad += 1

    # 6) overlay /config: help переводится на языке интерфейса (node-прогон сгенерированного файла)
    node_script = '''
const cfg = { keys: [
  { key: "sampling.temperature", help: "orig-temperature" },
  { key: "api_monitor", help: "orig-monitor" },
  { key: "unknown_key", help: "keep-me" },
] };
global.localStorage = { getItem() { return '"ru"'; } };
const orig = async () => ({ ok: true, status: 200, statusText: "OK",
  clone() { return { json: async () => cfg }; }, json: async () => cfg });
global.fetch = orig;
global.window = { fetch: orig };
global.Response = class { constructor(body, init) { this.body = body; this.init = init; } };
const fs = require("fs");
eval(fs.readFileSync(process.argv[1], "utf8"));
(async () => {
  const r = await window.fetch("/config");
  const j = JSON.parse(r.body);
  if (j.keys[0].help.indexOf("Сэмплирование: temperature") >= 0) console.log("ok temperature RU");
  else { console.log("FAIL temperature RU:", j.keys[0].help); process.exit(1); }
  if (j.keys[1].help.indexOf("API-монитор") >= 0) console.log("ok api_monitor RU");
  else { console.log("FAIL api_monitor:", j.keys[1].help); process.exit(1); }
  if (j.keys[2].help === "keep-me") console.log("ok unknown untouched");
  else { console.log("FAIL unknown:", j.keys[2].help); process.exit(1); }
})();
'''
    r = subprocess.run(["node", "-e", node_script, str(web / "restrata-i18n.js")], capture_output=True, text=True)
    out = r.stdout.strip()
    if r.returncode != 0 or out.count("ok") != 3:
        print("✗ overlay /config:", out or r.stderr[:300]); bad += 1
    else:
        print("✓ restrata-i18n.js: /config help → RU (неизвестные ключи не тронуты)")

    # 7) каталоги остались ПЛОСКИМИ + статические ключи на всех языках
    for code in ("ru", "de", "ja"):
        data = json.loads((web / "locales" / f"{code}.json").read_text(encoding="utf-8"))
        if any(isinstance(v, dict) for v in data.values()):
            print(f"✗ {code}.json: вложенные ключи (должен быть плоский)"); bad += 1
        for k in ("settings.card", "settings.dark", "facts.gpu", "cfg.save", "tab.settings"):
            if k not in data:
                print(f"✗ {code}.json: нет ключа {k}"); bad += 1
    if bad == 0:
        print("✓ локали: плоский формат + статические ключи на всех языках")
    ru = json.loads((web / "locales" / "ru.json").read_text(encoding="utf-8"))
    if ru.get("settings.card") != "Настройки" or ru.get("facts.experts") != "Эксперты в VRAM":
        print("✗ ru.json: RU-значения статических надписей неверны"); bad += 1

    # 8) index.html: разметка data-i18n добавлена
    html = (web / "index.html").read_text(encoding="utf-8")
    marks = ('data-i18n="settings.card"', 'data-i18n="settings.apikey"', 'data-i18n="settings.dark"',
             'data-i18n="cfg.title"', 'data-i18n="cfg.save"', 'data-i18n="about.model"',
             'data-i18n="about.tools.hint"', 'data-i18n-placeholder="settings.apikey.placeholder"',
             'data-i18n-label="settings.dark"', 'data-i18n="settings.note"')
    for probe in marks:
        if probe not in html:
            print("✗ index.html: нет", probe); bad += 1
    if all(pr in html for pr in marks):
        print("✓ index.html: статические надписи размечены data-i18n")

    # 9) app.js: метки фактов → tr() + сообщения cfg-карточки
    appjs = (web / "app.js").read_text(encoding="utf-8")
    probes = ['tr("facts.model", "Model")', 'tr("facts.gpu", "GPU")',
              'tr("cfg.nothing", "Nothing changed.")', 'tr("cfg.saved", "Saved ({keys})',
              'tr("cfg.notsaved", "Not saved")', 'tr("cfg.on", "on")', 'tr("cfg.off", "off")']
    for probe in probes:
        if probe not in appjs:
            print("✗ app.js: нет", probe); bad += 1
    if all(pr in appjs for pr in probes):
        print("✓ app.js: факты About → tr(), cfg-сообщения → tr()")

    # 10) вкладка Models: кнопка, секция, скрипт до app.js, локали
    html2 = (web / "index.html").read_text(encoding="utf-8")
    if 'id="view-models"' not in html2 or 'id="tab-btn-models"' not in html2:
        print("✗ вкладка Models не вставлена"); bad += 1
    else:
        print("✓ вкладка Models: кнопка + секция")
    mjs = web / "restrata-models.js"
    if not mjs.is_file():
        print("✗ restrata-models.js не скопирован"); bad += 1
    else:
        r = subprocess.run(["node", "--check", str(mjs)], capture_output=True, text=True)
        if r.returncode != 0: print("✗ restrata-models.js не парсится:", r.stderr[:200]); bad += 1
        else: print("✓ restrata-models.js скопирован, node --check ok")
    i_m = html2.find('src="web/restrata-models.js"')
    if i_m < 0:
        print("✗ нет тега restrata-models.js"); bad += 1
    else:
        print("✓ restrata-models.js подключён тегом")
    for code in ("ru", "de", "ja", "he"):
        data = json.loads((web / "locales" / f"{code}.json").read_text(encoding="utf-8"))
        for k in ("tab.models", "models.title", "models.load", "models.st.unavailable",
                  "cfg.default", "cfg.saved", "cfg.notsaved"):
            if k not in data:
                print(f"✗ {code}.json: нет {k}"); bad += 1
    ru2 = json.loads((web / "locales" / "ru.json").read_text(encoding="utf-8"))
    if ru2.get("tab.models") != "Модели" or ru2.get("cfg.default") != "по умолчанию":
        print("✗ ru.json: неверные значения вкладки Models / cfg"); bad += 1
    if bad == 0 or ru2.get("tab.models") == "Модели":
        print("✓ локали: ключи вкладки Models + cfg на всех языках")

    # 11) restrata-i18n.js: retranslate-логика
    js2 = (web / "restrata-i18n.js").read_text(encoding="utf-8")
    if "retranslateCfg" not in js2 or "CFG_ORIG" not in js2 or "setLanguage" not in js2:
        print("✗ restrata-i18n.js: нет retranslate-логики"); bad += 1
    else:
        print("✓ restrata-i18n.js: пере-перевод формы при смене языка")

    # 13) loadConfig триггерится и на settings/models (форма из вкладки Settings)
    if 'tab === "about" || tab === "settings" || tab === "models"' in appjs:
        print("✓ app.js: loadConfig триггерится на settings/models")
    else:
        print("✗ app.js: loadConfig не расширен на settings/models"); bad += 1

    # 14) карточка скачивания в секции Models (+ строка места на диске, CSS таблички описания)
    if all(s in html for s in ('id="dl-card"', 'data-i18n="dl.title"', 'id="dl-presets"',
                               'id="dl-repo"', 'id="dl-progress"', 'id="dl-cancel"', 'id="dl-disk"',
                               'id="dl-desc"')):
        print("✓ index.html: карточка скачивания (dl-*) + dl-disk + dl-desc в секции Models")
    else:
        print("✗ index.html: нет карточки скачивания/dl-disk/dl-desc"); bad += 1
    if ".m-desc{" in html and ".m-del{" in html and ".m-card{cursor:pointer}" in html \
            and ".dl-table-wrap{" in html and ".dl-t-name{" in html \
            and ".dl-table tbody tr.sel{" in html:
        print("✓ CSS: .m-desc, .m-del, cursor, таблица пресетов .dl-table-wrap/.dl-t-name/.sel")
    else:
        print("✗ CSS: нет .m-desc/.m-del/cursor/.dl-table-wrap/.dl-t-name/.sel"); bad += 1

    # 15) dl-ключи + описание/удаление/диск на всех языках
    for code in LOCALES:
        data = json.loads((web / "locales" / f"{code}.json").read_text(encoding="utf-8"))
        def flat2(node, prefix=""):
            out = {}
            for k, v in node.items():
                if isinstance(v, dict): out.update(flat2(v, f"{prefix}{k}."))
                else: out[f"{prefix}{k}"] = v
            return out
        f2 = flat2(data)
        miss = [k for k in ("dl.title", "dl.hint", "dl.start", "dl.cancel", "dl.needrepo",
                            "models.est.vramleast", "dl.preset.ornith",
                            "models.desc.title", "models.delete.confirm", "dl.disk", "dl.left",
                            "dl.desc.repo", "dl.desc.need", "dl.desc.note",
                            "dl.th.name", "dl.th.base", "dl.th.quant", "dl.th.size", "dl.th.purpose",
                            "dl.preset.qwen36", "dl.preset.ornith-mini", "dl.preset.clover",
                            "dl.preset.groot", "dl.preset.minicpmv",
                            "dl.preset.gemma4", "dl.preset.lfm25", "dl.preset.flint",
                            "dl.preset.kolibri",
                            "dl.th.speed", "dl.purpose.universal", "dl.purpose.coder",
                            "dl.purpose.coder-agent", "dl.downloaded", "dl.already")
                if k not in f2]
        if miss:
            print(f"✗ локали dl ({code}): нет {miss}"); bad += 1
            break
    else:
        print("✓ локали: dl-ключи + описание/удаление/диск на всех языках")

    # 16) качалка через :8085: относительные URL, без порт-инъекции, карточка видна
    mjs = (web / "restrata-models.js").read_text(encoding="utf-8")
    if "RESTRATA_DOWNLOADER_PORT" not in mjs and "DL_PORT" not in mjs \
            and '/api/downloads' in mjs and "location.protocol" not in mjs:
        print("✓ restrata-models.js: относительные /api/downloads, порт-инъекции нет")
    else:
        print("✗ restrata-models.js: остались порт/URL-привязки"); bad += 1
    if "data-sort-col" in mjs and "function dlSort" in mjs and "DL_COLS" in mjs \
            and "dl-t-name" in mjs and "exists" in mjs and "dl.already" in mjs \
            and "dl.th.base" in mjs and "p.base" in mjs:
        print("✓ restrata-models.js: таблица пресетов (DL_COLS), сортировка dlSort, exists/already")
    else:
        print("✗ restrata-models.js: нет DL_COLS/dlSort/exists/dl.already"); bad += 1
    if 'id="dl-card" hidden' not in html2:
        print("✓ index.html: карточка скачивания без hidden (видна всегда)")
    else:
        print("✗ index.html: dl-card всё ещё скрыта (hidden)"); bad += 1
    # fix-up для установок PR #38: секция уже вшита со hidden — повторный патч снимает
    (web / "index.html").write_text(
        html2.replace('id="dl-card"', 'id="dl-card" hidden', 1), encoding="utf-8")
    P.patch(web, REPO)
    html3 = (web / "index.html").read_text(encoding="utf-8")
    if 'id="dl-card" hidden' not in html3:
        print("✓ fix-up: повторный патч снимает hidden со старой установки")
    else:
        print("✗ fix-up: hidden не снят"); bad += 1
    # TTRACE remains in the DOM for upstream JS but is hidden, including on upgrades.
    old = html3.replace('<style id="restrata-hide-ttrace">.st-tab[data-tab="ttrace"]{display:none!important}</style>', '')
    upgraded = P.patch_index(old, [])
    upgraded_again = P.patch_index(upgraded, [])
    if upgraded_again.count('id="restrata-hide-ttrace"') != 1 or '.st-tab[data-tab="ttrace"]{display:none!important}' not in upgraded_again:
        print("✗ TTRACE hide migration"); bad += 1
    else:
        print("✓ TTRACE hidden after upgrade without duplicate CSS")
    # Обновление существующей вкладки замеров, без дублирования при повторе.
    legacy = html3.replace(P.BENCH_QUALITY, "", 1)
    fixed = P.patch_index(legacy, [])
    fixed_again = P.patch_index(fixed, [])
    if fixed.count('id="bench-quality-card"') == 1 and fixed_again.count('id="bench-quality-card"') == 1:
        print("✓ fix-up: диагностика добавлена в существующую вкладку без дублей")
    else:
        print("✗ fix-up: диагностика не добавлена или дублируется"); bad += 1
    old_diag = html3.replace(P.BENCH_INTELLIGENCE, "", 1).replace(
        '          <button class="st-btn" id="bench-quality-stop" type="button" disabled>Остановить</button>\n', "", 1)
    migrated = P.patch_index(old_diag, [])
    migrated_twice = P.patch_index(migrated, [])
    if (migrated_twice.count('id="bench-intelligence-card"') != 1 or
            migrated_twice.count('id="bench-quality-stop"') != 1):
        print("✗ diagnostic upgrade must add exactly one card and stop button"); bad += 1
    else:
        print("✓ diagnostic upgrade adds reasoning card and stop button once")
    if "dl.unavailable" not in json.dumps(json.loads(
            (web / "locales" / "ru.json").read_text(encoding="utf-8"))):
        print("✗ ru.json: нет dl.unavailable"); bad += 1
    else:
        print("✓ ru.json: dl.unavailable (сообщение при недоступности сервиса)")

    # 17) compose: БЕЗ отдельного контейнера/внешних портов; bootstrap в run.yml
    compose = (REPO / "docker-compose.web.yml").read_text(encoding="utf-8")
    runyml = (REPO / "docker-compose.run.yml").read_text(encoding="utf-8")
    if "downloader:" not in compose and "8091:8091" not in compose \
            and "./scripts/downloader.py:/workspace/downloader.py:ro" in compose \
            and "./scripts/patch-server-downloads.py:/workspace/patch-server-downloads.py:ro" in compose:
        print("✓ docker-compose.web.yml: сервиса downloader/портов нет, монтирования на месте")
    else:
        print("✗ docker-compose.web.yml: лишний сервис/порт или нет монтирований"); bad += 1
    if "downloader.py" in runyml and "patch-server-downloads" in runyml \
            and "DOWNLOADER_HOST" in runyml and "os.execv(PY, srv_cmd)" in runyml \
            and runyml.index("downloader.py") < runyml.index("os.execv(PY, srv_cmd)"):
        print("✓ docker-compose.run.yml: bootstrap запускает качалку до execv")
    else:
        print("✗ docker-compose.run.yml: нет врезки качалки в bootstrap"); bad += 1
    if "DOWNLOADER_HOST" in (REPO / "scripts" / "downloader.py").read_text(encoding="utf-8"):
        print("✓ downloader.py: бинд DOWNLOADER_HOST (по умолчанию 127.0.0.1)")
    else:
        print("✗ downloader.py: нет DOWNLOADER_HOST"); bad += 1

    # 18) вкладка Benchmark: кнопка, секция, benchmark.js, локали на 10 языках
    html4 = (web / "index.html").read_text(encoding="utf-8")
    for needle in ('id="tab-btn-benchmark"', 'data-tab="benchmark"', 'id="view-benchmark"',
                   'src="web/benchmark.js"', 'id="bench-long"', 'id="bench-rows"',
                   'id="bench-quality"', 'id="bench-quality-report"', 'id="bench-intelligence"',
                   'id="bench-intelligence-report"', 'src="web/model-diagnostics.js"'):
        if needle not in html4:
            print(f"✗ benchmark: в index.html нет {needle}"); bad += 1
    if not (web / "benchmark.js").is_file():
        print("✗ benchmark.js не скопирован в web/"); bad += 1
    else:
        print("✓ вкладка Benchmark: кнопка/секция/тег/benchmark.js")
    if html4.index('src="web/model-diagnostics.js"') > html4.index('src="web/benchmark.js"'):
        print("✗ diagnostics module must be loaded before benchmark.js"); bad += 1
    if not (web / "model-diagnostics.js").is_file():
        print("✗ diagnostics script missing"); bad += 1
    bench_keys = ("tab.benchmark", "bench.title", "bench.hint", "bench.short",
                  "bench.long", "bench.copy", "bench.clear", "bench.empty")
    bench_bad = 0
    for code in LOCALES:
        data = json.loads((web / "locales" / f"{code}.json").read_text(encoding="utf-8"))

        def flat2(node, prefix=""):
            out = {}
            for k, v in node.items():
                if isinstance(v, dict):
                    out.update(flat2(v, f"{prefix}{k}."))
                else:
                    out[f"{prefix}{k}"] = v
            return out

        f2 = flat2(data)
        ov = P.BENCH_OVERLAY.get(code, {})
        for key in bench_keys:
            if f2.get(key) != ov.get(key):
                print(f"✗ {code}.json: {key} = {f2.get(key)!r}, ожидалось {ov.get(key)!r}")
                bench_bad += 1
    bad += bench_bad
    if bench_bad == 0:
        print("✓ локали: 8 ключей Benchmark на всех 10 языках")

    print("TEST OK" if bad == 0 else f"TEST FAIL ({bad})")
    shutil.rmtree(root, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
