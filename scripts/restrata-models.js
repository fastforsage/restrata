/* restrata: вкладка «Модели» (аналог Models Infos конфигуратора strata-gfx906).
 * GET /api/models — карточки моделей (параметры, квантизация, контекст, оценки VRAM/RAM,
 * статус, причина недоступности), POST /api/models/load|unload — переключение,
 * POST /api/models/delete — удаление (конфиг + .gguf; текущую нельзя).
 * Клик по карточке раскрывает табличку описания модели.
 * Локализация — родной StrataI18n.tr + каталоги web/locales (ключи models.*, tab.models). */
(function () {
  "use strict";
  var list = document.getElementById("models-list");
  if (!list || list.dataset.rtr) return;
  list.dataset.rtr = "1";

  function tr(key, en, vars) {
    try { if (window.StrataI18n && window.StrataI18n.tr) return window.StrataI18n.tr(key, en, vars); } catch (e) {}
    return en || key;
  }
  function langOf() {
    try { if (window.StrataI18n && window.StrataI18n.lang) return window.StrataI18n.lang; } catch (e) {}
    return "en";
  }
  function apiKeyOf() {
    try { var v = sessionStorage.getItem("strata.monitor.key"); if (v) return v; } catch (e) {}
    try { var v2 = JSON.parse(localStorage.getItem("strata.apikey") || '""'); if (v2) return v2; } catch (e) {}
    return "1234"; // дефолт сервера (STRATA_API_TOKEN в compose)
  }
  function headers(post) {
    var h = {};
    if (post) h["Content-Type"] = "application/json";
    var k = apiKeyOf();
    if (k) h["Authorization"] = "Bearer " + k;
    return h;
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  // Curated display only: never delete files or hide them from the backend.
  var MODEL_FILES = ["flint-v1.1-Q4_K_M.gguf", "granite-4.0-h-small-Q4_K_M.gguf",
    "Huihui-gemma-4-26B-A4B-it-abliterated-Q4_K_M.gguf", "Inkling-2-Mini-IQ4_NL.gguf",
    "Inkling-2-Mini-Abliterated-ShortThink-V2.1-CodingAgent-UD-Q4_K_XL.gguf",
    "LeanQwen-35B-A3B-Q4_K_M.gguf", "Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf",
    "qwen38-27b-Q4_K_M.gguf", "medgemma-2-26B-A4B-it-Q6_K.gguf"];
  function modelFile(m) { return String((m && m.path) || "").split("/").pop(); }
  var MODELS_FRESH = false;
  function presetModel(p) {
    if (!MODELS_FRESH || !p || !MODELS || !Array.isArray(MODELS.models)) return null;
    var found = MODELS.models.filter(function (m) { return modelFile(m) === p.file; });
    if (!found.length) return null;
    for (var i = 0; i < found.length; i++) if (found[i].status === "loaded" || found[i].status === "loading") return found[i];
    return found.length === 1 ? found[0] : null;
  }
  var MODELS = null, BUSY = null, NOTE = "", pollTimer = null;
  var SELECTED = null, CLOSED = false;     // карточка с раскрытой табличкой описания
  var DL_SNAP = null, DL_PRESETS = null;   // последний снапшот качалки (место, пресеты)
  var DL_SEL = null;                       // выбранный пресет: клик = выбор, «Скачать» = старт
  var DL_SORT = { col: null, dir: 1 };      // сортировка таблицы пресетов (клик по шапке)

  function fmtParams(n) {
    if (typeof n !== "number" || !n) return null;
    if (n >= 1e9) return tr("models.chip.params", "{p}B", { p: (n / 1e9).toFixed(1) }).replace(".0B", "B");
    if (n >= 1e6) return tr("models.chip.params", "{p}M", { p: Math.round(n / 1e6) });
    return tr("models.chip.params", "{p}", { p: Math.round(n) });
  }
  function fmtCtx(n) {
    if (typeof n !== "number" || !n) return null;
    return n >= 1024 ? tr("models.chip.ctx", "ctx {c}", { c: Math.round(n / 1024) + "k" }) : tr("models.chip.ctx", "ctx {c}", { c: n });
  }
  /* RU-переводы типовых причин недоступности (rest и у панели); прочие языки — текст сервера */
  function problemText(p) {
    if (!p || langOf() !== "ru") return p;
    var rules = [
      [/no engine here runs a '([^']+)' model/, "нет движка для backend «{0}»"],
      [/engine is missing|engine .*not found/i, "движок не найден"],
      [/tokenizer/i, "токенизатор не найден"],
      [/model file/i, "файл модели не найден"],
    ];
    for (var i = 0; i < rules.length; i++) {
      var m = p.match(rules[i][0]);
      if (m) return m[1] ? rules[i][1].replace("{0}", m[1]) : rules[i][1];
    }
    return p;
  }
  var ST_KEY = { loaded: "models.st.loaded", loading: "models.st.loading", available: "models.st.available",
                 unloaded: "models.st.unloaded", unavailable: "models.st.unavailable" };

  /* табличка описания модели: раскрывается кликом по карточке */
  function descTable(m) {
    var rows = [];
    function add(label, val) {
      if (val === null || val === undefined || val === "" || val === false) return;
      rows.push("<tr><th>" + esc(label) + "</th><td>" + esc(String(val)) + "</td></tr>");
    }
    var p = m.path || "";
    add(tr("models.desc.id", "ID"), m.id);
    add(tr("models.desc.file", "File"), p ? p.split("/").pop() : "");
    add(tr("models.desc.path", "Path"), p);
    add(tr("models.desc.config", "Config"), m.config || "");
    add(tr("models.desc.backend", "Backend"), m.backend);
    var prm = fmtParams(m.params_total);
    if (prm) add(tr("models.desc.params", "Parameters"),
      prm + (m.params_active && m.params_active !== m.params_total ? " · A" + fmtParams(m.params_active) : ""));
    add(tr("models.desc.quant", "Quantization"), m.quantization);
    add(tr("models.desc.ctx", "Context"), fmtCtx(m.context));
    add(tr("models.desc.size", "File size"), typeof m.ram_gb === "number" && m.ram_gb ? m.ram_gb + " GiB" : "");
    if (m.vram_gb) {
      var v = "";
      if (typeof m.vram_gb === "object" && m.vram_gb.least != null)
        v = (m.vram_gb.all != null && m.vram_gb.all !== m.vram_gb.least)
          ? m.vram_gb.least + "–" + m.vram_gb.all + " GiB" : m.vram_gb.least + " GiB";
      else if (typeof m.vram_gb === "number") v = m.vram_gb + " GiB";
      add(tr("models.desc.vram", "VRAM"), v);
    }
    add(tr("models.desc.mm", "Multimodal"), m.multimodal ? tr("models.desc.yes", "yes") : "");
    add(tr("models.desc.mtp", "MTP (draft)"), m.mtp ? tr("models.desc.yes", "yes") : "");
    add(tr("models.desc.status", "Status"), tr(ST_KEY[m.status] || m.status, m.status));
    add(tr("models.desc.problem", "Problem"), m.problem ? problemText(m.problem) : "");
    return '<div class="m-desc-title">' + esc(tr("models.desc.title", "Model description")) + "</div>"
      + '<table class="m-desc">' + rows.join("") + "</table>";
  }

  function render() {
    var note = document.getElementById("models-note");
    if (note) {
      note.textContent = NOTE || "";
      note.hidden = !NOTE;
    }
    var visible = MODELS && Array.isArray(MODELS.models) ? MODELS.models.filter(function (m) { return MODEL_FILES.indexOf(modelFile(m)) >= 0; }) : [];
    if (!visible.length) {
      list.innerHTML = '<p class="muted small">' + esc(tr("models.empty", "No models found — is the models directory mounted?")) + "</p>";
      return;
    }
    var selId = SELECTED;
    if (!selId && !CLOSED) {                       // по умолчанию раскрыта карточка текущей модели
      for (var i = 0; i < visible.length; i++)
        if (visible[i].current) { selId = visible[i].id; break; }
    }
    list.innerHTML = visible.map(function (m) {
      var st = m.status || "available";
      var chips = [];
      var prm = fmtParams(m.params_total);
      if (prm) chips.push(esc(prm) + (m.params_active && m.params_active !== m.params_total
        ? " · A" + esc(fmtParams(m.params_active)) : ""));
      if (m.quantization) chips.push(esc(m.quantization));
      var ctx = fmtCtx(m.context);
      if (ctx) chips.push(esc(ctx));
      if (m.size_label) chips.push(esc(m.size_label));
      if (m.multimodal) chips.push(esc(tr("models.chip.mm", "multimodal")));
      var est = [];
      if (m.vram_gb) {
        if (typeof m.vram_gb === "object" && m.vram_gb.least != null) {
          if (m.vram_gb.all != null && m.vram_gb.all !== m.vram_gb.least)
            est.push(tr("models.est.vramleast", "от ≈{v} GiB VRAM", { v: m.vram_gb.least }));
          else
            est.push(tr("models.est.vram", "≈{v} GiB VRAM", { v: m.vram_gb.least }));
        } else if (typeof m.vram_gb === "number") est.push(tr("models.est.vram", "≈{v} GiB VRAM", { v: m.vram_gb }));
      }
      if (typeof m.ram_gb === "number" && m.ram_gb) est.push(tr("models.est.ram", "≈{r} GiB весов в RAM", { r: m.ram_gb }));
      var btn = "";
      if (BUSY === m.id) btn = '<span class="muted small">' + esc(st === "loading" || st === "unloaded" || st === "unavailable" ? tr("models.loading", "Loading…") : tr("models.unloading", "Unloading…")) + "</span>";
      else if (st === "loaded") btn = '<button class="st-btn" type="button" data-unload="' + esc(m.id) + '">' + esc(tr("models.unload", "Unload")) + "</button>";
      else if ((st === "available" || st === "unloaded") && (!m.current || st === "unloaded")) btn = '<button class="st-btn" type="button" data-load="' + esc(m.id) + '">' + esc(tr("models.load", "Load")) + "</button>";
      var delBtn = (BUSY !== m.id && !m.current && st !== "loading")
        ? '<button class="st-btn m-del" type="button" data-delete="' + esc(m.id) + '">' + esc(tr("models.delete", "Delete")) + "</button>"
        : "";
      return '<div class="m-card' + (m.current ? " current" : "") + (selId === m.id ? " open" : "") + '" data-id="' + esc(m.id) + '">'
        + '<div class="m-head"><strong>' + esc(m.display_name || m.id) + "</strong>"
        + '<span class="m-tag ' + esc(st) + '">' + esc(tr(ST_KEY[st] || st, st)) + "</span>"
        + (m.current ? '<span class="m-chip">' + esc(tr("models.current", "current")) + "</span>" : "")
        + "</div>"
        + (chips.length ? '<div class="m-chips">' + chips.map(function (c) { return '<span class="m-chip">' + c + "</span>"; }).join("") + "</div>" : "")
        + (est.length ? '<div class="m-est">' + est.map(esc).join(" · ") + "</div>" : "")
        + (st === "unavailable" && m.problem ? '<div class="m-problem">' + esc(problemText(m.problem)) + "</div>" : "")
        + (selId === m.id ? descTable(m) : "")
        + ((btn || delBtn) ? '<div class="m-actions">' + btn + delBtn + "</div>" : "")
        + "</div>";
    }).join("");
  }

  function poll() {
    fetch("api/models", { cache: "no-store", headers: headers(false) })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (x) { MODELS = x; MODELS_FRESH = true; render(); if (DL_PRESETS) renderPresets(DL_PRESETS); })
      .catch(function (e) { MODELS_FRESH = false; if (!MODELS) { MODELS = { models: [] }; render(); } else if (e && String(e.message || e).indexOf("401") >= 0) { NOTE = "HTTP 401"; render(); } if (DL_PRESETS) renderPresets(DL_PRESETS); });
  }
  function act(id, kind) {
    if (BUSY) return;
    BUSY = id;
    render();
    fetch("api/models/" + kind, { method: "POST", headers: headers(true), body: JSON.stringify({ model: id }) })
      .then(function (r) { return r.json().then(function (b) { return { ok: r.ok, status: r.status, body: b }; }); })
      .then(function (res) {
        BUSY = null;
        if (!res.ok) {
          var e0 = res.body && res.body.error;
          var msg = (e0 && (typeof e0 === "string" ? e0 : e0.message))
            || (res.body && res.body.status === "busy" ? tr("models.st.loading", "loading") : "")
            || "HTTP " + res.status;
          NOTE = tr(kind === "load" ? "models.fail.load" : "models.fail.unload",
            kind === "load" ? "Failed to load — {0}" : "Failed to unload — {0}", msg);
        } else NOTE = "";
        poll();
        render();
      })
      .catch(function (e) {
        BUSY = null;
        NOTE = tr(kind === "load" ? "models.fail.load" : "models.fail.unload",
          kind === "load" ? "Failed to load — {0}" : "Failed to unload — {0}", (e && e.message) || e);
        render();
      });
  }

  function del(id) {
    if (BUSY) return;
    var ms = (MODELS && MODELS.models) || [], m = null;
    for (var i = 0; i < ms.length; i++) if (ms[i].id === id) m = ms[i];
    var name = m ? (m.display_name || m.id) : id;
    if (!confirm(tr("models.delete.confirm",
      "Delete model “{name}”? The file and its config are removed for good.", { name: name }))) return;
    BUSY = id;
    render();
    fetch("api/models/delete", { method: "POST", headers: headers(true), body: JSON.stringify({ model: id }) })
      .then(function (r) { return r.json().then(function (b) { return { ok: r.ok, status: r.status, body: b }; }); })
      .then(function (res) {
        BUSY = null;
        if (!res.ok) {
          var e0 = res.body && res.body.error;
          var msg = (e0 && (typeof e0 === "string" ? e0 : e0.message)) || "HTTP " + res.status;
          NOTE = tr("models.fail.delete", "Failed to delete — {msg}", { msg: msg });
        } else {
          NOTE = tr("models.deleted", "Model “{name}” deleted", { name: name });
          if (SELECTED === id) SELECTED = null;
        }
        poll();
        render();
      })
      .catch(function (e) {
        BUSY = null;
        NOTE = tr("models.fail.delete", "Failed to delete — {msg}", { msg: (e && e.message) || e });
        render();
      });
  }

  list.addEventListener("click", function (ev) {
    var b = ev.target;
    while (b && b !== list && !(b.getAttribute && (b.getAttribute("data-load") || b.getAttribute("data-unload") || b.getAttribute("data-delete")))) b = b.parentNode;
    if (b && b !== list) {
      if (b.getAttribute("data-load")) act(b.getAttribute("data-load"), "load");
      else if (b.getAttribute("data-unload")) act(b.getAttribute("data-unload"), "unload");
      else del(b.getAttribute("data-delete"));
      return;
    }
    // клик по карточке (не по кнопке) — раскрыть/скрыть табличку описания
    var c = ev.target;
    while (c && c !== list && !(c.getAttribute && c.getAttribute("data-id"))) c = c.parentNode;
    if (c && c !== list) {
      var id = c.getAttribute("data-id");
      if (SELECTED === id) { SELECTED = null; CLOSED = true; }
      else { SELECTED = id; CLOSED = false; }
      render();
    }
  });
  var refresh = document.getElementById("models-refresh");
  if (refresh) refresh.addEventListener("click", poll);
  document.addEventListener("click", function (ev) {
    var b = ev.target && ev.target.closest ? ev.target.closest('.st-tab[data-tab="models"]') : null;
    if (b) setTimeout(poll, 10);
  });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });
  poll();
  pollTimer = setInterval(function () {
    var sec = document.getElementById("view-models");
    if (!sec || sec.hidden || document.hidden) return;
    poll();
  }, 3000);

  /* ---------- качалка: /api/downloads на том же :8085 (прокси → downloader в контейнере) ---------- */
  var dlBusy = false, dlPolling = false, dlFailures = 0, dlReportedJob = null;
  function dlApi(method, path, body) {
    return fetch(path, { method: method, headers: headers(!!body), cache: "no-store",
      body: body !== undefined ? JSON.stringify(body) : undefined });
  }
  /* идентификатор модели — тем же правилом, что entrypoint.sh/downloader.py */
  function modelSlug(file) {
    var stem = String(file || "").replace(/^.*[\\\/]/, "").replace(/\.gguf$/i, "");
    var s = stem.toLowerCase().replace(/-00001-of-\d{5}$/, "")
      .replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "");
    return s || "model";
  }
  /* «Загрузить» у скачанной строки: конфиг регистрирует качалка (_ensure_model_config),
     здесь — штатный POST /api/models/load, как в карточке выше */
  function dlLoad(name) {
    var p = DL_PRESETS && DL_PRESETS[name];
    var m = presetModel(p);
    if (!p || !p.exists || p.download_only || !m || (m.status !== "available" && m.status !== "unloaded") || (m.current && m.status !== "unloaded")) return;
    dlMsg("", "");
    dlApi("POST", "/api/models/load", { model: m.id })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok) {
          var d = res.d || {};
          dlMsg((d.error && d.error.message) || d.message || tr("dl.failed", "failed"), "err");
          return;
        }
        dlMsg(tr("dl.switching", "Switching…"));
        poll();
      })
      .catch(function (e) { dlMsg(tr("dl.failed", "failed") + " — " + ((e && e.message) || e), "err"); });
  }
  var DL_UNAVAIL = "Download service unavailable — run ./manage.sh restart.";
  function dlMsg(msg, cls) {
    var e = document.getElementById("dl-msg");
    if (!e) return;
    e.textContent = msg || "";
    e.hidden = !msg;
    e.style.color = cls === "err" ? "#f85149" : "";
  }
  function fmtSize(b) { return b ? (b / 1e9).toFixed(1) + " GB" : ""; }
  /* колонки таблицы пресетов: данные — из PRESETS (README «Проверенные модели»).
     sort — значение для сортировки (клик по шапке); None → «—» в ячейке. */
  var DL_COLS = [
    { key: "name", th: "dl.th.name", en: "Name",
      sort: function (p) { return String(p.title || "").toLowerCase(); } },
    { key: "base", th: "dl.th.base", en: "Base model",
      sort: function (p) { return String(p.base || "").toLowerCase(); } },
    { key: "quant", th: "dl.th.quant", en: "Quant",
      sort: function (p) { return p.quant || "zzz"; } },
    { key: "size", th: "dl.th.size", en: "Size",
      sort: function (p) { return parseFloat(p.size) || 0; } },
    { key: "ctx", th: "dl.th.ctx", en: "Context",
      sort: function (p) { return p.ctx || 0; } },
    { key: "speed", th: "dl.th.speed", en: "Speed, tok/s",
      sort: function (p) { return p.speed ? parseFloat(p.speed) : -1; } },
    { key: "mtp", th: "dl.th.mtp", en: "MTP",
      sort: function (p) { return p.mtp ? 1 : 0; } },
    { key: "ru", th: "dl.th.ru", en: "Russian",
      sort: function (p) { return p.ru ? parseFloat(p.ru) : -1; } },
    { key: "purpose", th: "dl.th.purpose", en: "Purpose",
      sort: function (p) { return String(p.purpose || "").toLowerCase(); } },
  ];
  function presetCell(c, p) {
    var v = "";
    if (c.key === "base") v = p.base || "—";
    else if (c.key === "quant") v = p.quant || "—";
    else if (c.key === "size") v = p.size || "—";
    else if (c.key === "ctx") v = p.ctx ? (p.ctx >= 1024 ? Math.round(p.ctx / 1024) + "k" : p.ctx) : "—";
    else if (c.key === "speed") v = p.speed || "—";
    else if (c.key === "mtp") v = p.mtp ? "✓" : "—";
    else if (c.key === "ru") v = p.ru || "—";
    else if (c.key === "purpose") v = p.purpose ? tr("dl.purpose." + p.purpose, p.purpose) : "—";
    return esc(String(v));
  }
  function directGgufUrl(p) {
    var repo = String((p && p.repo) || ""), file = String((p && p.file) || "");
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]*\/[A-Za-z0-9][A-Za-z0-9._-]*$/.test(repo) ||
        !/^[A-Za-z0-9][A-Za-z0-9._-]*\.gguf$/i.test(file)) return "";
    return "https://huggingface.co/" + repo + "/resolve/main/" + encodeURIComponent(file);
  }
  function renderPresets(presets) {
    DL_PRESETS = presets || null;
    var box = document.getElementById("dl-presets");
    if (!box) return;
    // Curated download table only; existing installed models remain untouched.
    // The approved presets remain selectable even before download.
    var allowed = ["ornith", "gemma4", "leanqwen", "inkling", "inkling-codingagent-q4", "granite4", "flint", "pplx", "nemotron", "medgemma2"];
    var names = Object.keys(presets || {}).filter(function (name) {
      return allowed.indexOf(name) >= 0 && presets[name];
    });
    if (DL_SORT.col) {
      var col = null;
      for (var i = 0; i < DL_COLS.length; i++) if (DL_COLS[i].key === DL_SORT.col) col = DL_COLS[i];
      if (col) names.sort(function (a, b) {
        var va = col.sort(presets[a]), vb = col.sort(presets[b]);
        return (va < vb ? -1 : va > vb ? 1 : 0) * DL_SORT.dir;
      });
    }
    var head = DL_COLS.map(function (c) {
      var ind = DL_SORT.col === c.key ? (DL_SORT.dir === 1 ? " ▲" : " ▼") : "";
      return "<th" + (DL_SORT.col === c.key ? ' class="sorted"' : "")
        + ' data-sort-col="' + c.key + '">' + esc(tr(c.th, c.en)) + ind + "</th>";
    }).join("");
    var rows = names.map(function (name) {
      var p = presets[name];
      var m = presetModel(p);
      var st = m && m.status;
      var canLoad = m && (st === "available" || st === "unloaded") && (!m.current || st === "unloaded");
      var state = m ? tr(ST_KEY[st] || st, st || "unknown") : tr("models.st.unknown", langOf() === "ru" ? "Статус неизвестен" : "Status unknown");
      var nameCell = '<td class="dl-t-name"><strong>' + esc(p.title || name) + "</strong>"
        + (p.download_only ? '<span class="m-chip">' + esc(tr("dl.downloadonly", "Download only")) + '</span>' : "")
        + (p.exists ? '<span class="m-chip dl-exists">' + esc(tr("dl.downloaded", "downloaded")) + "</span>"
             + (p.download_only ? "" : '<span class="m-chip dl-model-status">' + esc(state) + "</span>")
             + (!p.download_only && canLoad ? '<button type="button" class="st-btn dl-load" data-dl-load="' + esc(name) + '">'
             + esc(tr("models.load", "Load")) + "</button>" : "") : '<span class="m-chip">' + esc(tr("dl.notdownloaded", langOf() === "ru" ? "не скачана" : "not downloaded")) + "</span>")
        + (!p.exists ? '<button type="button" class="st-btn dl-download" data-dl-start="' + esc(name) + '">'
             + esc(tr("dl.start", "Download")) + '</button>' : "")
        + (directGgufUrl(p) ? '<a class="st-btn dl-direct" href="' + esc(directGgufUrl(p))
             + '" target="_blank" rel="noopener noreferrer">GGUF ↗</a>' : "")
        + (p.projector && p.exists ? '<button type="button" class="st-btn dl-vision" data-dl-vision="' + esc(name) + '">'
             + esc(p.projector.experimental
               ? (langOf() === "ru" ? "Видение экспериментально (не проверено)" : "Experimental vision (unverified)")
               : (p.projector.exists ? tr("dl.vision.enable", "Enable images (verify mmproj)") : tr("dl.vision.download", "Download mmproj"))) + '</button>' : "")
        + '<div class="dl-t-sub">' + esc(p.file || name) + "</div></td>";
      var cells = DL_COLS.filter(function (c) { return c.key !== "name"; })
        .map(function (c) { return "<td>" + presetCell(c, p) + "</td>"; }).join("");
      return '<tr data-preset="' + esc(name) + '"' + (DL_SEL === name ? ' class="sel"' : "") + ">"
        + nameCell + cells + "</tr>";
    }).join("");
    box.innerHTML = '<div class="dl-table-wrap"><table class="dl-table">'
      + "<thead><tr>" + head + "</tr></thead><tbody>" + rows + "</tbody></table></div>";
  }
  function dlSort(key) {
    if (DL_SORT.col === key) DL_SORT.dir = -DL_SORT.dir;
    else { DL_SORT.col = key; DL_SORT.dir = 1; }
    renderPresets(DL_PRESETS);
  }

  /* клик по пресету — только ВЫБОР (описание ниже); скачивание — по кнопке «Скачать» */
  function dlSelect(name) {
    DL_SEL = DL_SEL === name ? null : name;
    var ri = document.getElementById("dl-repo"), fi = document.getElementById("dl-file");
    if (DL_SEL && ri) ri.value = "";
    if (DL_SEL && fi) fi.value = "";
    renderPresets(DL_PRESETS);
    renderDlDesc();
  }
  /* табличка описания выбранного пресета: репозиторий, нотка, нужное место (файл/вес — в таблице) */
  function renderDlDesc() {
    var box = document.getElementById("dl-desc");
    if (!box) return;
    var p = DL_SEL && DL_PRESETS && DL_PRESETS[DL_SEL];
    if (!p) { box.hidden = true; box.innerHTML = ""; return; }
    var rows = [];
    function add(label, val) {
      if (val === null || val === undefined || val === "") return;
      rows.push("<tr><th>" + esc(label) + "</th><td>" + esc(String(val)) + "</td></tr>");
    }
    // файл/размер/квант/контекст — в таблице выше; здесь только то, чего там нет
    // Only construct links for a strictly validated Hugging Face repo/file.
    var repo = String(p.repo || "");
    var file = String(p.file || "");
    if (/^[A-Za-z0-9][A-Za-z0-9._-]*\/[A-Za-z0-9][A-Za-z0-9._-]*$/.test(repo)) {
      var modelUrl = "https://huggingface.co/" + repo;
      var links = '<a href="' + esc(modelUrl) + '" target="_blank" rel="noopener noreferrer">' + esc(repo) + '</a>';
      if (/^[A-Za-z0-9][A-Za-z0-9._-]*\.gguf$/i.test(file))
        links += ' · <a href="' + esc(modelUrl + "/blob/main/" + encodeURIComponent(file)) + '" target="_blank" rel="noopener noreferrer">GGUF</a>';
      rows.push("<tr><th>" + esc(tr("dl.desc.repo", "Repository")) + "</th><td>" + links + "</td></tr>");
    } else { add(tr("dl.desc.repo", "Repository"), p.repo); }
    add(tr("dl.desc.note", "Description"), tr("dl.preset." + DL_SEL, p.note || ""));
    var need = Math.ceil(Math.max((p.bytes || 0) / 1e9 + 2, p.min_disk_gb || 20));
    add(tr("dl.desc.need", "Space needed"), "≥ " + need + " GB");
    box.innerHTML = '<div class="m-desc-title">' + esc(tr("models.desc.title", "Model description")) + "</div>"
      + '<table class="m-desc">' + rows.join("") + "</table>";
    box.hidden = false;
  }
  function renderJob(job) {
    var prog = document.getElementById("dl-progress"), bar = document.getElementById("dl-bar"),
        st = document.getElementById("dl-status"), name = document.getElementById("dl-name");
    if (!prog) return;
    if (!job) {
      prog.hidden = true;
      return;
    }
    prog.hidden = false;
    name.textContent = (job.preset ? job.preset + " · " : "") + (job.file || "");
    var cancel = document.getElementById("dl-cancel");
    if (cancel) cancel.hidden = !(job.state === "downloading" || job.state === "checking");
    var live = job.state === "downloading" || job.state === "checking";
    bar.style.width = (job.state === "checking" ? 100 : Math.min(100, job.pct || 0)) + "%";
    var bits = [];
    if (job.state === "finished") bits.push(tr("dl.done", "done"));
    else if (job.state === "checking") bits.push(tr("dl.checking", "verifying sha256…"));
    else if (job.state === "cancelled") bits.push(tr("dl.cancelled", "cancelled"));
    else if (job.state === "error") { bits.push(tr("dl.failed", "failed") + (job.error ? " — " + job.error : "")); }
    else {
      if (job.pct != null) bits.push((job.pct || 0) + "%");
      if (job.bytes_total > 0) {
        bits.push((fmtSize(job.bytes_done || 0) || "0.0 GB") + " / " + fmtSize(job.bytes_total));
        var left = job.bytes_total - (job.bytes_done || 0);
        if (left > 0) bits.push(tr("dl.left", "{v} left", { v: fmtSize(left) }));
      } else if (job.bytes_done) bits.push(fmtSize(job.bytes_done));
      if (job.speed_mibs) bits.push(job.speed_mibs + " MiB/s");
      if (job.eta_s != null) bits.push("ETA " + (job.eta_s > 90 ? Math.round(job.eta_s / 60) + " min" : job.eta_s + " s"));
    }
    st.textContent = bits.join(" · ");
    if (job.state === "finished") {
      var donePreset = job.preset && DL_PRESETS && DL_PRESETS[job.preset];
      dlMsg(job.projector ? tr("dl.vision.ready", "Projector ready. If this model is loaded, switch away and back or restart the service to activate images.") :
        donePreset && donePreset.download_only ? tr("dl.downloadonly.ready", "Downloaded. The inference engine is not yet supported.") :
        tr("dl.appear", "Готово — модель появится в списке выше через пару секунд."), "");
      setTimeout(function () { dlBusy = false; poll(); renderJob(null); }, 2500);
    } else if (job.state === "error" || job.state === "cancelled") {
      dlMsg(job.state === "error" ? tr("dl.failed", "failed") + (job.error ? " — " + job.error : "") : tr("dl.cancelled", "cancelled"), "err");
      dlBusy = false;
    } else {
      dlMsg("", "");
    }
  }
  function dlPoll() {
    // One request at a time: older failed responses must not overwrite newer
    // progress. Keep polling after failures, including the first page load.
    if (dlPolling) return;
    dlPolling = true;
    var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    var timeout = controller ? setTimeout(function () { controller.abort(); }, 10000) : null;
    fetch("/api/downloads", { method: "GET", headers: headers(false), cache: "no-store",
                               signal: controller ? controller.signal : undefined })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (data) {
        if (!data || typeof data !== "object" || !data.presets || typeof data.presets !== "object")
          throw new Error("invalid download status");
        dlFailures = 0;
        DL_SNAP = data;
        try {
          if (!data.job || data.job.state === "downloading" || data.job.state === "checking") dlMsg("", "");
          var dEl = document.getElementById("dl-disk");
          if (dEl && data.disk_free_gb != null) {
            dEl.textContent = tr("dl.disk", "Free {free} GB of {total} GB",
              { free: data.disk_free_gb, total: data.disk_total_gb != null ? data.disk_total_gb : "?" });
            dEl.hidden = false;
          }
          var card = document.getElementById("dl-card");
          if (!card) return;
          var changed = !DL_PRESETS || Object.keys(data.presets).length !== Object.keys(DL_PRESETS).length;
          if (!changed) changed = Object.keys(data.presets).some(function (name) {
            return !DL_PRESETS[name] || data.presets[name].exists !== DL_PRESETS[name].exists ||
              !!(data.presets[name].projector && data.presets[name].projector.exists) !==
              !!(DL_PRESETS[name].projector && DL_PRESETS[name].projector.exists);
          });
          if (!card.dataset.presets || changed) { renderPresets(data.presets); card.dataset.presets = "1"; }
          var job = data.job;
          if (job && (job.state === "downloading" || job.state === "checking")) renderJob(job);
          else if (job && dlReportedJob !== job.job_id) { dlReportedJob = job.job_id; renderJob(job); }
          else if (!job) renderJob(null);
          if (!job || (job.state !== "downloading" && job.state !== "checking")) dlBusy = false;
        } catch (e) {
          // A rendering problem is not evidence that the downloader is down.
          console.error("restrata: download status display:", e);
          dlMsg(tr("dl.displayerror", "Download status received, but could not be displayed."), "err");
        }
      }, function (e) {
        dlFailures++;
        // A single missed poll does not mean that an ongoing download stopped.
        if (!DL_SNAP || dlFailures >= 3) {
          var detail = e && e.message ? " (" + e.message + ")" : "";
          dlMsg(tr("dl.pollerror", "Download status unavailable; retrying. The download may still be running.") + detail, "err");
        }
      })
      .then(function () { if (timeout) clearTimeout(timeout); dlPolling = false; }, function (e) {
        if (timeout) clearTimeout(timeout);
        dlPolling = false;
        console.error("restrata: download status:", e);
      });
  }
  function dlStart(spec) {
    if (dlBusy) return;
    // файл уже в каталоге — качать занять нечего (бейдж «скачана» в таблице)
    if (spec.preset && DL_PRESETS && DL_PRESETS[spec.preset] && DL_PRESETS[spec.preset].exists) {
      dlMsg(tr("dl.already", "This model is already downloaded"), "err");
      return;
    }
    // проверка места ДО старта (для пресетов с известным размером); сервер дополнительно отвечает 507
    if (spec.preset && DL_SNAP && DL_PRESETS && DL_PRESETS[spec.preset]
        && typeof DL_SNAP.disk_free_gb === "number") {
      var p = DL_PRESETS[spec.preset];
      var need = Math.max((p.bytes || 0) / 1e9 + 2, p.min_disk_gb || 20);
      if (DL_SNAP.disk_free_gb < need) {
        dlMsg(tr("dl.diskshort", "Not enough space: {free} GB free, {need} GB needed",
          { free: DL_SNAP.disk_free_gb, need: Math.ceil(need) }), "err");
        return;
      }
    }
    dlBusy = true;
    dlApi("POST", "/api/downloads", spec).then(function (r) { return r.json().then(function (b) { return { ok: r.ok, b: b }; }); })
      .then(function (res) {
        if (!res.ok) {
          dlMsg(tr("dl.failed", "failed") + (res.b && res.b.error ? " — " + (res.b.error.message || "") : ""), "err");
          dlBusy = false;
          return;
        }
        dlMsg("", "");
        DL_SEL = null;                       // стартовал — выбор сброшен, чипы без подсветки
        renderPresets(DL_PRESETS);
        renderDlDesc();
        renderJob(res.b.job);
        dlPoll();
      })
      .catch(function (e) { dlMsg(tr("dl.failed", "failed") + " — " + (e && e.message || e), "err"); dlBusy = false; });
  }
  // делегирование: пресеты (в dl-card), «Загрузить» скачанной строки, старт кастома и отмена — ниже
  var dlCard = document.getElementById("dl-card");
  if (dlCard) dlCard.addEventListener("click", function (ev) {
    var t = ev.target;
    // Direct file links must navigate without selecting the containing row.
    if (t && t.closest && t.closest("a.dl-direct")) return;
    while (t && t !== dlCard && !(t.getAttribute && (t.getAttribute("data-sort-col")
      || t.getAttribute("data-preset") || t.getAttribute("data-dl-start") || t.getAttribute("data-dl-load") || t.getAttribute("data-dl-vision"))))
      t = t.parentNode;
    if (!t || t === dlCard) return;
    if (t.getAttribute("data-sort-col")) { dlSort(t.getAttribute("data-sort-col")); return; }
    if (t.getAttribute("data-dl-start")) { dlStart({ preset: t.getAttribute("data-dl-start") }); return; }
    if (t.getAttribute("data-dl-load")) { dlLoad(t.getAttribute("data-dl-load")); return; }
    if (t.getAttribute("data-dl-vision")) { dlStart({ projector: t.getAttribute("data-dl-vision") }); return; }
    dlSelect(t.getAttribute("data-preset"));
  });
  var dlStartBtn = document.getElementById("dl-custom-start");
  if (dlStartBtn) dlStartBtn.addEventListener("click", function () {
    var repo = (document.getElementById("dl-repo") || {}).value || "";
    var file = (document.getElementById("dl-file") || {}).value || "";
    if (repo && repo.indexOf("/") >= 0 && file) { dlStart({ repo: repo, file: file }); return; }
    if (DL_SEL) { dlStart({ preset: DL_SEL }); return; }
    dlMsg(tr("dl.needrepo", "Pick a preset or enter an org/repo and the .gguf file name."), "err");
  });
  // ввод в поля кастома сбрасывает выбор пресета (взаимоисключающие режимы)
  function dlClearSel() {
    if (!DL_SEL) return;
    DL_SEL = null;
    renderPresets(DL_PRESETS);
    renderDlDesc();
  }
  var repoI = document.getElementById("dl-repo"), fileI = document.getElementById("dl-file");
  if (repoI) repoI.addEventListener("input", dlClearSel);
  if (fileI) fileI.addEventListener("input", dlClearSel);
  var dlCancelBtn = document.getElementById("dl-cancel");
  if (dlCancelBtn) dlCancelBtn.addEventListener("click", function () { dlApi("POST", "/api/downloads/cancel", {}).catch(function () {}); });
  document.addEventListener("click", function (ev) {
    if (ev.target && ev.target.closest && ev.target.closest('.st-tab[data-tab="models"]')) setTimeout(dlPoll, 10);
  });
  dlPoll();
  setInterval(function () {
    var sec = document.getElementById("view-models");
    if (sec && !sec.hidden && !document.hidden) dlPoll();
  }, 2000);
})();
