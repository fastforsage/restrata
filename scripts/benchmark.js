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
      var done = function () {
        if (settled) return;
        settled = true;
        try { s.remove(); } catch (e) {}
        resolve(window.PANEL_DATA || null);
      };
      s.src = "web/panel-data.js?t=" + Date.now();
      s.onload = done;
      s.onerror = done;
      document.head.appendChild(s);
      setTimeout(done, 3000);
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
    ["bench-short", "bench-long"].forEach(function (id) {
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

  function boot() {
    var bShort = el("bench-short"), bLong = el("bench-long"),
        bCopy = el("bench-copy"), bClear = el("bench-clear");
    if (!bShort || !bLong) return;                    // вкладка не проинжекчена
    var heads = ["thTime", "thTest", "thSec", "thTok", "thEff", "thEng", "thHit", "thEv"];
    var ths = document.querySelectorAll("#bench-t thead th");
    for (var i = 0; i < ths.length && i < heads.length; i++) ths[i].textContent = t(heads[i]);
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
