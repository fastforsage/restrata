// scripts/benchmark.js — вкладка «Замеры» (Benchmark) родного веба :8085.
//
// Два прогона, повторяющих методику manage.sh (INSTALL §9.3):
//   короткий — прогрев + замер (бинарный поиск, max_tokens 220, temp 0.6);
//   длинный  — прогрев коротким + один замер на 1500 токенов (база decode).
// Статистика движка (tok/s, expert cache hit, вытеснения) приходит из strata.log
// через panel-data.js (metrics-writer.py): поле done_count растёт на каждый
// «done:» — вкладка ждёт прироста после замера и не схватывает старую строку;
// evict_count считает вытеснения «expert cache N -> M», дельта = за замер.
// История — localStorage strata.bench (последние 100 строк); «Копировать результат»
// отдаёт готовый текст построчно для вставки в чат.
"use strict";
(function () {
  var LANG = "en";
  try { LANG = JSON.parse(localStorage.getItem("strata.lang") || '"en"'); } catch (e) {}

  var S = {
    ru: {
      thTime: "Время", thTest: "Тест", thSec: "Сек", thTok: "Ток", thEff: "Эфф т/с",
      thEng: "Движок т/с", thHit: "Hit %", thEv: "Вытесн",
      warm: "Прогрев…", meas: "Замер…", eng: "Жду статистику движка (~2 с)…",
      ok: "Готово", copied: "Скопировано в буфер", cleared: "История очищена",
      err: "Ошибка", norun: "Прогонов ещё нет.", short: "короткий", long: "длинный"
    },
    en: {
      thTime: "Time", thTest: "Test", thSec: "Sec", thTok: "Tok", thEff: "Eff t/s",
      thEng: "Engine t/s", thHit: "Hit %", thEv: "Evict",
      warm: "Warmup…", meas: "Measuring…", eng: "Waiting for engine stats (~2 s)…",
      ok: "Done", copied: "Copied to clipboard", cleared: "History cleared",
      err: "Error", norun: "No runs yet.", short: "short", long: "long"
    }
  };
  function t(k) { var d = S[LANG] || S.en; return (k in d) ? d[k] : S.en[k]; }
  function el(id) { return document.getElementById(id); }

  function apiKey() {
    var k = "";
    try { k = sessionStorage.getItem("strata.monitor.key") || ""; } catch (e) {}
    try { k = k || JSON.parse(localStorage.getItem("strata.apikey") || '""'); } catch (e) {}
    return k || "1234";
  }

  var SHORT_MSGS = [
    { role: "system", content: "Отвечай кратко на русском языке." },
    { role: "user", content: "Напиши на Python короткую функцию бинарного поиска с аннотациями типов и одной строкой пояснения." }
  ];
  var LONG_MSGS = [
    { role: "user", content: "Подробный разбор четырёх сортировок — пузырьковой, быстрой, слиянием и вставками: по 400 слов на каждую, с примерами кода на Python." }
  ];

  async function probe(msgs, maxTokens, temperature) {
    var body = { messages: msgs, max_tokens: maxTokens };
    if (temperature !== undefined) body.temperature = temperature;
    var t0 = performance.now();
    var r = await fetch("/v1/chat/completions", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + apiKey() },
      body: JSON.stringify(body)
    });
    var wall = (performance.now() - t0) / 1000;
    if (!r.ok) {
      var txt = "";
      try { txt = (await r.text()).slice(0, 200); } catch (e) {}
      throw new Error("HTTP " + r.status + " " + txt);
    }
    var data = await r.json();
    var toks = (data.usage && data.usage.completion_tokens) || 0;
    return { wall: wall, tokens: toks };
  }

  function loadPanel() {
    return new Promise(function (resolve) {
      var settled = false;
      var s = document.createElement("script");
      var timer;
      var done = function (ok) {
        if (settled) return;
        settled = true;
        if (timer) clearTimeout(timer);
        try { s.remove(); } catch (e) {}
        resolve(ok ? (window.PANEL_DATA || null) : null);
      };
      s.src = "web/panel-data.js?t=" + Date.now();
      s.onload = function () { done(true); };
      s.onerror = function () { done(false); };
      timer = setTimeout(function () { done(false); }, 3000);
      document.head.appendChild(s);
    });
  }

  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  // Ждём, пока strata.done_count превысит prev (метрика выросла = строка done: записана).
  async function waitForDone(prev, ms) {
    var deadline = Date.now() + (ms || 8000);
    var last = null;
    while (Date.now() < deadline) {
      last = await loadPanel();
      var st = last && last.strata;
      if (st && typeof st.done_count === "number" &&
          typeof prev === "number" && st.done_count > prev) return last;
      await sleep(600);
    }
    return last;
  }

  var LS = "strata.bench";
  function loadHist() {
    try { return JSON.parse(localStorage.getItem(LS) || "[]"); } catch (e) { return []; }
  }
  function saveHist(h) {
    try { localStorage.setItem(LS, JSON.stringify(h.slice(-100))); } catch (e) {}
  }

  function fmt(v, n) {
    if (v === null || v === undefined || isNaN(v)) return "-";
    return Number(v).toFixed(n === undefined ? 1 : n);
  }

  function rowLine(r) {
    var d = new Date(r.ts);
    var p = function (x) { return (x < 10 ? "0" : "") + x; };
    var when = d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) +
               " " + p(d.getHours()) + ":" + p(d.getMinutes());
    var ev = (r.evict === null || r.evict === undefined) ? "-" :
             (r.evict >= 0 ? "+" : "") + r.evict;
    return when + " | " + r.name + " | " + fmt(r.wall) + " s | " + r.tokens +
           " tok | eff " + fmt(r.eff) + " | engine " + fmt(r.tps) +
           " | hit " + fmt(r.hit) + "% | evict " + ev +
           (r.vram ? " | vram " + r.vram : "");
  }

  function render() {
    var h = loadHist();
    var tb = el("bench-rows"), tbl = el("bench-t"), emp = el("bench-empty");
    if (!tb) return;
    if (tbl) tbl.hidden = h.length === 0;
    if (emp) emp.hidden = h.length > 0;
    tb.innerHTML = h.slice().reverse().map(function (r) {
      var ev = (r.evict === null || r.evict === undefined) ? "-" :
               (r.evict >= 0 ? "+" : "") + r.evict;
      var d = new Date(r.ts);
      var p = function (x) { return (x < 10 ? "0" : "") + x; };
      return "<tr><td>" + p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds()) +
        "</td><td>" + r.name + "</td><td>" + fmt(r.wall) + "</td><td>" + r.tokens +
        "</td><td>" + fmt(r.eff) + "</td><td>" + fmt(r.tps) +
        "</td><td>" + fmt(r.hit) + "</td><td>" + ev + "</td></tr>";
    }).join("");
  }

  function status(msg, isErr) {
    var s = el("bench-status");
    if (!s) return;
    s.hidden = false;
    s.textContent = msg;
    s.style.color = isErr ? "#f85149" : "";
  }

  function setBusy(on) {
    ["bench-short", "bench-long", "bench-quality", "bench-intelligence", "bench-all"].forEach(function (id) {
      var b = el(id);
      if (b) b.disabled = !!on;
    });
  }

  var busy = false;
  async function run(kind) {
    if (busy) return;
    busy = true;
    setBusy(true);
    try {
      status(t("warm"));
      var pre = await loadPanel();
      await probe(SHORT_MSGS, 220, 0.6);              // прогрев — как manage.sh test
      var p0;
      if (pre && pre.strata && typeof pre.strata.done_count === "number") {
        await waitForDone(pre.strata.done_count);     // строка прогрева записана
        p0 = await loadPanel();
      } else {
        await sleep(2500);
        p0 = await loadPanel();
      }
      status(t("meas"));
      var res;
      if (kind === "short") res = await probe(SHORT_MSGS, 220, 0.6);
      else res = await probe(LONG_MSGS, 1500);        // длинный: та же тема, что в базе
      status(t("eng"));
      var p1;
      if (p0 && p0.strata && typeof p0.strata.done_count === "number") {
        p1 = await waitForDone(p0.strata.done_count);
      } else {
        await sleep(3000);
        p1 = await loadPanel();
      }
      var e0 = (p0 && p0.strata) || null;
      var e1 = (p1 && p1.strata) || null;
      var row = {
        ts: Date.now(),
        name: kind === "short" ? t("short") : t("long"),
        wall: res.wall,
        tokens: res.tokens,
        eff: res.tokens / Math.max(res.wall, 0.001),
        tps: e1 ? e1.decode_tps : null,
        hit: e1 ? e1.expert_hit_pct : null,
        evict: (e0 && e1 && typeof e0.evict_count === "number" && typeof e1.evict_count === "number")
          ? e1.evict_count - e0.evict_count : null,
        vram: (e1 && e1.experts && e1.experts.vram)
          ? (e1.experts.vram + "/" + e1.experts.total) : null
      };
      var h = loadHist();
      h.push(row);
      saveHist(h);
      render();
      status(t("ok"));
    } catch (e) {
      status(t("err") + ": " + (e && e.message ? e.message : e), true);
    } finally {
      busy = false;
      setBusy(false);
    }
  }

  async function copyAll() {
    var h = loadHist();
    if (!h.length) { status(t("norun")); return; }
    var text = h.map(rowLine).join("\n");
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        throw new Error("no clipboard api");
      }
      status(t("copied"));
    } catch (e) {
      try {
        var ta = document.createElement("textarea");
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
        status(t("copied"));
      } catch (e2) {
        status(t("err") + ": " + (e2 && e2.message ? e2.message : e2), true);
      }
    }
  }

  // Diagnostic uses only fixed synthetic prompts; no generated code or tool is executed.
  var Q = LANG === "ru" ? {
    title: "Диагностика модели", run: "Проверить модель", copy: "Копировать отчёт",
    hint: "4 запроса: русский, Python, вызов инструмента и поиск в контексте (~20 тыс. символов). Ничего не исполняется. Отчёт не сохраняется; проверьте его перед отправкой.",
    running: "Диагностика", done: "Диагностика завершена. Проверьте и скопируйте отчёт.",
    copied: "Отчёт скопирован", fail: "Не удалось скопировать: выделите текст вручную"
  } : {
    title: "Model diagnostic", run: "Run diagnostic", copy: "Copy report",
    hint: "4 requests: Russian, Python, tool calling and context retrieval (~20k characters). Nothing is executed. Report is not stored; review before sharing.",
    running: "Diagnostic", done: "Diagnostic complete. Review and copy the report.",
    copied: "Report copied", fail: "Could not copy: select the report manually"
  };
  function qualityText(id, text) { var x = el(id); if (x) x.textContent = text; }
  async function qualityModel(nemotronOnly) {
    try {
      var r = await fetch("/api/models", { cache: "no-store", headers: { Authorization: "Bearer " + apiKey() } });
      if (!r.ok) return null;
      var d = await r.json();
      var active = (d.models || []).find(function (m) { return m.current; });
      // "current" is just the selected configuration; an unloaded model can
      // auto-start when probed. Never load or switch a model in diagnostics.
      if (!active || active.status !== "loaded") return null;
      if (nemotronOnly && active.backend !== "nemotron_h_moe") return null;
      return String(active.id || active.display_name || "") || null;
    } catch (e) { return null; }
  }
  async function qualityProbe(test, model, signal) {
    var body = { messages: test.messages, temperature: 0, max_tokens: test.maxTokens || 600 };
    if (model) body.model = model;
    if (test.tools) { body.tools = test.tools; body.tool_choice = "auto"; }
    if (test.chatTemplateKwargs) body.chat_template_kwargs = test.chatTemplateKwargs;
    if (test.stream) body.stream = true;
    var started = performance.now();
    var ctl = new AbortController();
    var timeout = setTimeout(function () { ctl.abort(); }, 300000);
    if (signal) { if (signal.aborted) ctl.abort(); else signal.addEventListener("abort", function () { ctl.abort(); }, {once:true}); }
    try {
      var r = await fetch("/v1/chat/completions", { method: "POST", signal: ctl.signal,
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + apiKey() }, body: JSON.stringify(body) });
      if (!r.ok) throw new Error("HTTP " + r.status + " " + (await r.text()).slice(0, 600));
      if (test.stream) {
        if (!r.body || !r.body.getReader) throw new Error("streaming response body unavailable");
        var reader = r.body.getReader(), decoder = new TextDecoder(), buffer = "", full = "", reasoning = "", usage = {}, finish = null, doneMarker = false;
        while (true) {
          var chunk = await reader.read();
          buffer += decoder.decode(chunk.value || new Uint8Array(), {stream:!chunk.done});
          if (buffer.length > 1000000 || full.length > 100000 || reasoning.length > 100000) throw new Error("stream too large");
          var lines = buffer.split(/\r?\n/); buffer = lines.pop();
          for (var i = 0; i < lines.length; i++) {
            var line = lines[i]; if (!line.startsWith("data:")) continue;
            var payload = line.slice(5).trim();
            if (payload === "[DONE]") { doneMarker = true; continue; }
            if (!payload) continue;
            var event = JSON.parse(payload), c = event.choices && event.choices[0];
            if (event.error) throw new Error("Stream error: " + String(event.error.message || "unknown error"));
            if (c && c.delta && typeof c.delta.content === "string") full += c.delta.content;
            if (c && c.delta && typeof c.delta.reasoning_content === "string") reasoning += c.delta.reasoning_content;
            if (event.usage) usage = event.usage;
            if (c && c.finish_reason) finish = c.finish_reason;
          }
          if (chunk.done) break;
        }
        if (!doneMarker) throw new Error("stream ended without [DONE]");
        return {seconds:(performance.now() - started) / 1000, usage:usage, finish:finish, content:full, reasoning:reasoning || null, tool_calls:[], stream_done:true};
      }
      var text = await r.text();
      var data = JSON.parse(text), choice = data.choices && data.choices[0];
      if (!choice || !choice.message) throw new Error("response has no choices[0].message");
      var msg = choice.message, usage = data.usage || {}, seconds = (performance.now() - started) / 1000;
      return { seconds: seconds, usage: usage, finish: choice.finish_reason || null,
        content: msg.content, tool_calls: msg.tool_calls || [], reasoning: msg.reasoning_content || null };
    } finally { clearTimeout(timeout); }
  }
  async function qualityMemory() {
    var data = await loadPanel();
    if (!data) return "unavailable";
    var gpu = data.gpu && data.gpu[0] || {}, host = data.host || {}, st = data.strata || {};
    var age = typeof data.ts === "number" ? Math.round(Date.now() / 1000 - data.ts) : null;
    return JSON.stringify({sample_ts: data.ts || null, sample_age_s: age, gpu: gpu.card || null,
      vram_used_gib: gpu.vram_used_gib == null ? null : gpu.vram_used_gib,
      vram_total_gib: gpu.vram_total_gib == null ? null : gpu.vram_total_gib,
      ram_total_gib: host.ram_total_gib == null ? null : host.ram_total_gib,
      ram_available_gib: host.ram_avail_gib == null ? null : host.ram_avail_gib,
      vmlck_gib: st.vmlck_gib == null ? null : st.vmlck_gib,
      vmswap_gib: st.vmswap_gib == null ? null : st.vmswap_gib});
  }
  async function nemotronTemplateInfo() {
    try {
      var r = await fetch("/props", {cache:"no-store", headers:{Authorization:"Bearer " + apiKey()}});
      if (!r.ok) return "props HTTP " + r.status;
      var d = await r.json(), source = d.chat_template;
      var result = {context:d.default_generation_settings && d.default_generation_settings.n_ctx,
        has_template:typeof source === "string" && source.length > 0,
        enable_thinking:typeof source === "string" && source.includes("enable_thinking"),
        truncate_history_thinking:typeof source === "string" && source.includes("truncate_history_thinking")};
      if (result.has_template && window.crypto && window.crypto.subtle && typeof TextEncoder !== "undefined") {
        var hash = await window.crypto.subtle.digest("SHA-256", new TextEncoder().encode(source));
        result.sha256 = Array.from(new Uint8Array(hash)).map(function(b){return b.toString(16).padStart(2,"0");}).join("");
        result.matches_pinned_reference = result.sha256 === "58933db77d3099b4f78c55a38347a72e1ea05b97d6bd8f38775303dc0194e0a9";
      } else result.sha256 = "unavailable";
      return JSON.stringify(result);
    } catch(e) { return "unavailable: " + (e.message || e); }
  }
  async function nemotronCacheInfo() {
    try {
      var r=await fetch("/api/downloads/diagnostics/nemotron-cache", {cache:"no-store", headers:{Authorization:"Bearer " + apiKey()}});
      return r.ok ? JSON.stringify(await r.json()) : "HTTP " + r.status;
    } catch(e) { return "unavailable: " + (e.message || e); }
  }
  var diagnosticController = null;
  async function runDiagnostic(mode) {
    if (busy) return;
    var diag = window.RestrataDiagnostics;
    var prefix = mode === "intelligence" ? "bench-intelligence" : "bench-quality";
    var output = el(prefix + "-report"), copy = el(prefix + "-copy"), stop = el(prefix + "-stop");
    if (!diag) { qualityText(prefix + "-status", "Модуль диагностики не загружен. Обновите страницу."); return; }
    busy = true; setBusy(true);
    diagnosticController = new AbortController();
    if (copy) copy.disabled = true;
    if (stop) stop.disabled = false;
    if (output) output.value = "";
    try {
      var before = await qualityMemory();
      var report = await diag.run(mode, {probe:qualityProbe, currentModel:function () { return qualityModel(false); }, signal:diagnosticController.signal,
        progress:function (n, total, name) { qualityText(prefix + "-status", n + "/" + total + ": " + name); },
        onUpdate:function (partial) {
          if (output) output.value = diag.format(partial) + "\n\nПамять до (снимок, не пик): " + before;
          if (copy && partial.rows.length) copy.disabled = false;
        }});
      var after = await qualityMemory();
      if (output) output.value = diag.format(report) + "\n\nПамять до (снимок, не пик): " + before + "\nПамять после (снимок, не пик): " + after;
      qualityText(prefix + "-status", report.cancelled ? "Остановлено" : report.changed ? "Модель изменилась — проверка остановлена" : "Готово. Проверьте отчёт.");
      if (copy) copy.disabled = false;
    } catch (e) { qualityText(prefix + "-status", "Ошибка: " + (e && e.message || e)); }
    finally { diagnosticController = null; if (stop) stop.disabled = true; busy = false; setBusy(false); }
  }
  var allController = null, allOwnsGpuJob = false;
  async function gpuDiagnostic(method, cancel) {
    var r = await fetch("/api/downloads/diagnostics" + (cancel ? "/cancel" : ""), {
      method:method, headers:{Authorization:"Bearer " + apiKey(), "Content-Type":"application/json"}
    });
    if (!r.ok) {
      var body = "";
      try { body = (await r.text()).slice(0, 1200); } catch (_) {}
      throw new Error("GPU diagnostics HTTP " + r.status + (body ? ": " + body : ""));
    }
    return r.json();
  }
  async function runAll() {
    if (busy) return;
    var out = el("bench-all-report"), copy = el("bench-all-copy"), stop = el("bench-all-stop");
    var sections = ["ReStrata — полная диагностика", "Начало (UTC): " + new Date().toISOString()];
    function show() { if (out) out.value = sections.join("\n\n"); if (copy) copy.disabled = false; }
    busy = true; setBusy(true); allController = new AbortController(); allOwnsGpuJob = false;
    if (stop) stop.disabled = false;
    show();
    try {
      sections[1] += "\nПамять до (снимок, не пик): " + await qualityMemory(); show();
      qualityText("bench-all-status", "Синтетические GPU-тесты…");
      try {
        var started = await gpuDiagnostic("POST", false); allOwnsGpuJob = true;
        sections[2] = "GPU:\n" + (started.log || "Задание запущено; ожидаем журнал."); show();
        if (allController.signal.aborted) await gpuDiagnostic("POST", true);
        var gpu;
        do {
          gpu = await gpuDiagnostic("GET", false);
          sections[2] = "GPU:\n" + gpu.log; show();
          if (gpu.state === "running") await new Promise(function(resolve) { setTimeout(resolve, 700); });
        } while (gpu.state === "running");
        allOwnsGpuJob = false;
        if (gpu.state !== "finished") sections.push("GPU: " + gpu.state);
      } catch (e) {
        sections[2] = (sections[2] || "GPU:") + "\nERROR — " + (e.message || e);
        if (allOwnsGpuJob) {
          try { await gpuDiagnostic("POST", true); sections[2] += "\nЗапрошена остановка GPU-теста."; }
          catch (_) { sections[2] += "\nОстановка не подтверждена; действует серверный таймаут."; }
          allOwnsGpuJob = false;
        }
        show();
      }
      if (!allController.signal.aborted) {
        if (await qualityModel(true)) { sections.push("Chat template и контекст: " + await nemotronTemplateInfo()); show(); }
        for (var mode of ["diagnostic", "intelligence"]) {
          if (allController.signal.aborted) break;
          var idx = sections.length;
          qualityText("bench-all-status", mode === "diagnostic" ? "Проверка API модели…" : "Мини-тест рассуждения…");
          try {
            var report = await window.RestrataDiagnostics.run(mode, {
              probe:qualityProbe, currentModel:function () { return qualityModel(true); }, signal:allController.signal,
              progress:function(n, total, name) { qualityText("bench-all-status", n + "/" + total + ": " + name); },
              onUpdate:function(partial) { sections[idx] = window.RestrataDiagnostics.format(partial); show(); }
            });
            sections[idx] = window.RestrataDiagnostics.format(report); show();
            if (report.changed || report.cancelled || report.failure_latched) {
              if (report.failure_latched) { sections.push("SKIP остальные проверки: Nemotron требует выгрузки после ошибки слоя."); show(); }
              break;
            }
          } catch(e) {
            sections[idx] = "SKIP " + mode + ": Nemotron не загружена или недоступна; другие модели не запускаются. " + (e.message || e);
            show();
            // Both checks need the same loaded Nemotron; avoid trying another model.
            break;
          }
        }
      }
      if (await qualityModel(true)) sections.push("Nemotron cache (снимок счётчиков): " + await nemotronCacheInfo());
      sections.push("Память после (снимок, не пик): " + await qualityMemory());
      sections.push(allController.signal.aborted ? "ОСТАНОВЛЕНО" : "Завершено (UTC): " + new Date().toISOString());
      show(); qualityText("bench-all-status", allController.signal.aborted ? "Остановлено" : "Готово. Проверьте отчёт и статусы SKIP/ERROR.");
    } finally { allController = null; allOwnsGpuJob = false; if (stop) stop.disabled = true; busy = false; setBusy(false); }
  }
  function stopAll() {
    if (allController) allController.abort();
    if (allOwnsGpuJob) gpuDiagnostic("POST", true).catch(function(e) { qualityText("bench-all-status", "Не удалось остановить GPU-тест: " + e.message); });
  }

  async function copyReport(prefix) {
    var out = el(prefix + "-report");
    if (!out || !out.value) return;
    try { await navigator.clipboard.writeText(out.value); qualityText(prefix + "-status", Q.copied); }
    catch (e) { out.focus(); out.select(); qualityText(prefix + "-status", Q.fail); }
  }

  function boot() {
    var bShort = el("bench-short"), bLong = el("bench-long"),
        bCopy = el("bench-copy"), bClear = el("bench-clear");
    if (!bShort || !bLong) return;                    // вкладка не проинжекчена
    var heads = ["thTime", "thTest", "thSec", "thTok", "thEff", "thEng", "thHit", "thEv"];
    var ths = document.querySelectorAll("#bench-t thead th");
    for (var i = 0; i < ths.length && i < heads.length; i++) ths[i].textContent = t(heads[i]);
    qualityText("bench-quality-title", Q.title);
    qualityText("bench-quality-hint", Q.hint);
    qualityText("bench-quality", Q.run);
    qualityText("bench-quality-copy", Q.copy);
    var qualityButton = el("bench-quality"), qualityCopy = el("bench-quality-copy");
    if (qualityButton) qualityButton.onclick = function () { return runDiagnostic("diagnostic"); };
    if (qualityCopy) qualityCopy.onclick = function () { return copyReport("bench-quality"); };
    qualityText("bench-quality-hint", LANG === "ru" ? "До 7 запросов: A/B/A, контекст, инструмент без исполнения и потоковый ответ. Модель остаётся загруженной; проверка занимает ресурсы." : "Up to 7 requests: A/B/A, context retrieval, tool call without execution and streaming. Uses the loaded model.");
    var intel = el("bench-intelligence"), intelCopy = el("bench-intelligence-copy");
    if (intel) intel.onclick = function () { return runDiagnostic("intelligence"); };
    if (intelCopy) intelCopy.onclick = function () { return copyReport("bench-intelligence"); };
    ["bench-quality-stop", "bench-intelligence-stop"].forEach(function (id) {
      var b = el(id); if (b) b.onclick = function () { if (diagnosticController) diagnosticController.abort(); };
    });
    var all = el("bench-all"), allStop = el("bench-all-stop"), allCopy = el("bench-all-copy");
    if (all) all.onclick = runAll;
    if (allStop) allStop.onclick = stopAll;
    if (allCopy) allCopy.onclick = function () { return copyReport("bench-all"); };
    bShort.onclick = function () { run("short"); };
    bLong.onclick = function () { run("long"); };
    bCopy.onclick = copyAll;
    bClear.onclick = function () {
      try { localStorage.removeItem(LS); } catch (e) {}
      render();
      status(t("cleared"));
    };
    render();
  }

  boot();
})();
