/* restrata: вкладка «Модели» (аналог Models Infos конфигуратора strata-gfx906).
 * GET /api/models — карточки моделей (параметры, квантизация, контекст, оценки VRAM/RAM,
 * статус, причина недоступности), POST /api/models/load|unload — переключение.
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

  var MODELS = null, BUSY = null, NOTE = "", pollTimer = null;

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

  function render() {
    var note = document.getElementById("models-note");
    if (note) {
      note.textContent = NOTE || "";
      note.hidden = !NOTE;
    }
    if (!MODELS || !MODELS.models || !MODELS.models.length) {
      list.innerHTML = '<p class="muted small">' + esc(tr("models.empty", "No models found — is the models directory mounted?")) + "</p>";
      return;
    }
    list.innerHTML = MODELS.models.map(function (m) {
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
        if (typeof m.vram_gb === "object" && m.vram_gb.least)
          est.push(tr("models.est.vramrange", "≈{a}–{b} GiB VRAM", { a: m.vram_gb.least, b: m.vram_gb.full || m.vram_gb.least }));
        else if (typeof m.vram_gb === "number") est.push(tr("models.est.vram", "≈{v} GiB VRAM", { v: m.vram_gb }));
      }
      if (typeof m.ram_gb === "number" && m.ram_gb) est.push(tr("models.est.ram", "≈{r} GiB RAM", { r: m.ram_gb }));
      var btn = "";
      if (BUSY === m.id) btn = '<span class="muted small">' + esc(st === "loading" || st === "unloaded" || st === "unavailable" ? tr("models.loading", "Loading…") : tr("models.unloading", "Unloading…")) + "</span>";
      else if (st === "loaded") btn = '<button class="st-btn" type="button" data-unload="' + esc(m.id) + '">' + esc(tr("models.unload", "Unload")) + "</button>";
      else if (st === "available" || st === "unloaded") btn = '<button class="st-btn" type="button" data-load="' + esc(m.id) + '">' + esc(tr("models.load", "Load")) + "</button>";
      return '<div class="m-card' + (m.current ? " current" : "") + '">'
        + '<div class="m-head"><strong>' + esc(m.display_name || m.id) + "</strong>"
        + '<span class="m-tag ' + esc(st) + '">' + esc(tr(ST_KEY[st] || st, st)) + "</span>"
        + (m.current ? '<span class="m-chip">' + esc(tr("models.current", "current")) + "</span>" : "")
        + "</div>"
        + (chips.length ? '<div class="m-chips">' + chips.map(function (c) { return '<span class="m-chip">' + c + "</span>"; }).join("") + "</div>" : "")
        + (est.length ? '<div class="m-est">' + est.map(esc).join(" · ") + "</div>" : "")
        + (st === "unavailable" && m.problem ? '<div class="m-problem">' + esc(problemText(m.problem)) + "</div>" : "")
        + (btn ? '<div class="m-actions">' + btn + "</div>" : "")
        + "</div>";
    }).join("");
  }

  function poll() {
    fetch("api/models", { cache: "no-store", headers: headers(false) })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (x) { MODELS = x; render(); })
      .catch(function (e) { if (!MODELS) { MODELS = { models: [] }; render(); } else if (e && String(e.message || e).indexOf("401") >= 0) { NOTE = "HTTP 401"; render(); } });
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

  list.addEventListener("click", function (ev) {
    var b = ev.target;
    while (b && b !== list && !(b.getAttribute && (b.getAttribute("data-load") || b.getAttribute("data-unload")))) b = b.parentNode;
    if (!b || b === list) return;
    if (b.getAttribute("data-load")) act(b.getAttribute("data-load"), "load");
    else act(b.getAttribute("data-unload"), "unload");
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
})();
