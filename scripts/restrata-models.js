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

  /* ---------- качалка: restrata-downloader (:PORT, тот же API-ключ) ---------- */
  var DL_PORT = String(window.RESTRATA_DOWNLOADER_PORT || "");
  var dlBusy = false, dlTimer = null;
  function dlUrl(path) { return location.protocol + "//" + location.hostname + ":" + DL_PORT + path; }
  function dlApi(method, path, body) {
    var h = headers(!!body);
    if (DL_PORT) h["Authorization"] = "Bearer " + apiKeyOf(); // тот же ключ, что у сервера
    return fetch(dlUrl(path), { method: method, headers: h,
      body: body !== undefined ? JSON.stringify(body) : undefined });
  }
  function dlMsg(msg, cls) {
    var e = document.getElementById("dl-msg");
    if (!e) return;
    e.textContent = msg || "";
    e.hidden = !msg;
    e.style.color = cls === "err" ? "#f85149" : "";
  }
  function fmtSize(b) { return b ? (b / 1e9).toFixed(1) + " GB" : ""; }
  function renderPresets(presets) {
    var box = document.getElementById("dl-presets");
    if (!box) return;
    box.innerHTML = Object.keys(presets || {}).map(function (name) {
      var p = presets[name];
      var note = tr("dl.preset." + name, p.note || "");
      return '<button class="st-btn dl-preset" type="button" data-preset="' + esc(name) + '" title="' + esc(note) + '">'
        + esc(name) + (p.size ? " · " + esc(p.size) : "") + "</button>";
    }).join("");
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
      if (job.speed_mibs) bits.push(job.speed_mibs + " MiB/s");
      if (job.eta_s != null) bits.push("ETA " + (job.eta_s > 90 ? Math.round(job.eta_s / 60) + " min" : job.eta_s + " s"));
    }
    st.textContent = bits.join(" · ");
    if (job.state === "finished") {
      dlMsg(tr("dl.appear", "Готово — модель появится в списке выше через пару секунд."), "");
      setTimeout(function () { dlBusy = false; poll(); renderJob(null); }, 2500);
    } else if (job.state === "error" || job.state === "cancelled") {
      dlMsg(job.state === "error" ? tr("dl.failed", "failed") + (job.error ? " — " + job.error : "") : tr("dl.cancelled", "cancelled"), "err");
      dlBusy = false;
    } else {
      dlMsg("", "");
    }
  }
  function dlPoll() {
    if (!DL_PORT) return;
    dlApi("GET", "/api/downloads").then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        var card = document.getElementById("dl-card");
        if (!card) return;
        if (!res.ok || !res.d) { card.hidden = true; return; }
        card.hidden = false;
        if (!card.dataset.presets) { renderPresets(res.d.presets); card.dataset.presets = "1"; }
        var j = res.d.job;
        renderJob(j && (j.state === "downloading" || j.state === "checking") ? j : null);
        if (j && (j.state === "downloading" || j.state === "checking") && !dlTimer) {
          dlTimer = setInterval(function () {
            var sec = document.getElementById("view-models");
            if (!sec || sec.hidden) return;
            dlPoll();
          }, 1200);
        } else if (!(j && (j.state === "downloading" || j.state === "checking")) && dlTimer) {
          clearInterval(dlTimer); dlTimer = null;
        }
      })
      .catch(function () { var card = document.getElementById("dl-card"); if (card) card.hidden = true; });
  }
  function dlStart(spec) {
    if (dlBusy) return;
    dlBusy = true;
    dlApi("POST", "/api/downloads", spec).then(function (r) { return r.json().then(function (b) { return { ok: r.ok, b: b }; }); })
      .then(function (res) {
        if (!res.ok) {
          dlMsg(tr("dl.failed", "failed") + (res.b && res.b.error ? " — " + (res.b.error.message || "") : ""), "err");
          dlBusy = false;
          return;
        }
        dlMsg("", "");
        renderJob(res.b.job);
        dlPoll();
      })
      .catch(function (e) { dlMsg(tr("dl.failed", "failed") + " — " + (e && e.message || e), "err"); dlBusy = false; });
  }
  // делегирование: пресеты (в dl-card), старт кастома и отмена — ниже
  var dlCard = document.getElementById("dl-card");
  if (dlCard) dlCard.addEventListener("click", function (ev) {
    var t = ev.target;
    if (t && t.getAttribute && t.getAttribute("data-preset")) dlStart({ preset: t.getAttribute("data-preset") });
  });
  var dlStartBtn = document.getElementById("dl-custom-start");
  if (dlStartBtn) dlStartBtn.addEventListener("click", function () {
    var repo = (document.getElementById("dl-repo") || {}).value || "";
    var file = (document.getElementById("dl-file") || {}).value || "";
    if (!repo || repo.indexOf("/") < 0 || !file) {
      dlMsg(tr("dl.needrepo", "Укажите репозиторий org/repo и имя .gguf файла."), "err");
      return;
    }
    dlStart({ repo: repo, file: file });
  });
  var dlCancelBtn = document.getElementById("dl-cancel");
  if (dlCancelBtn) dlCancelBtn.addEventListener("click", function () { dlApi("POST", "/api/downloads/cancel", {}).catch(function () {}); });
  document.addEventListener("click", function (ev) {
    if (ev.target && ev.target.closest && ev.target.closest('.st-tab[data-tab="models"]')) setTimeout(dlPoll, 10);
  });
  if (DL_PORT) dlPoll(); else { var dc = document.getElementById("dl-card"); if (dc) dc.hidden = true; }
})();
