// DOM-смоук apimon.js: стаб DOM + fetch, гоняет boot/refresh на синтетике; RU и EN режимы.
"use strict";
const fs = require("fs");
const realSetTimeout = setTimeout;

function fakeEl(tag) {
  const el = {
    tagName: tag, id: "", textContent: "", hidden: false, disabled: false, value: "",
    style: {}, dataset: {}, children: [], className: "",
    classList: { add(){}, remove(){}, toggle(){}, contains(){ return false; } },
    setAttribute(name, val) { if (name === "id" && typeof byId !== "undefined") byId[val] = this; else if (String(name).indexOf("dataset.") === 0) this.dataset[String(name).slice(8)] = val; else if (name === "hidden") this.hidden = true; },
    getAttribute(){ return null; },
    appendChild(c){ this.children.push(c); c.parent = this; return c; },
    replaceChildren(){ this.children = []; for (const c of arguments) if (c) { this.children.push(c); c.parent = this; } },
    removeChild(c){ this.children = this.children.filter(x => x !== c); },
    addEventListener(){}, removeEventListener(){}, focus(){}, closest(){ return null; },
    querySelector(){ return null; }, querySelectorAll(){ return []; },
    onclick: null, oninput: null, onchange: null, onsubmit: null,
  };
  let _html = "";
  Object.defineProperty(el, "innerHTML", {
    get() { return _html; },
    set(v) { _html = v; el.children = []; },
    configurable: true,
  });
  return el;
}
const byId = {};
const src = fs.readFileSync(__dirname + "/../scripts/apimon.js", "utf8");
for (const m of src.matchAll(/el\("([a-z0-9-]+)"\)/g)) byId[m[1]] = fakeEl("div");
const root = fakeEl("div");
byId["am-root"] = root;

let LANG = "ru";
global.window = { StrataI18n: { get lang() { return LANG; } } };
global.document = {
  readyState: "complete", hidden: false, activeElement: null,
  head: fakeEl("head"), body: fakeEl("body"),
  getElementById(id) { return byId[id] || null; },
  createElement(tag) { return fakeEl(tag); },
  addEventListener(){},
};
global.localStorage = { getItem(){ return null; }, setItem(){}, removeItem(){} };
global.sessionStorage = { getItem(){ return null; }, setItem(){} };
Object.defineProperty(global, "navigator", { value: { clipboard: { async writeText(){ return; } } }, configurable: true });
const intervalFns = [];
global.setInterval = (fn) => { intervalFns.push(fn); return intervalFns.length; };
global.clearInterval = () => {};
global.setTimeout = (fn, ms) => realSetTimeout(fn, ms || 0);
global.clearTimeout = () => {};

const STATUS = { model: "ornith-35b", loaded: true, activity: { in_flight: 1 }, auto_load: false };
const REQUESTS = { requests: [
  { id: "r1", path: "/v1/chat/completions", model: "ornith-35b", state: "generating", stream: true,
    started_at: Math.floor(Date.now() / 1000) - 5, wallclock_s: null, http_status: 200 },
  { id: "r2", path: "/v1/chat/completions", model: "ornith-35b", state: "completed", stream: false,
    started_at: Math.floor(Date.now() / 1000) - 60, wallclock_s: 12.34, http_status: 200,
    usage: { prompt_tokens: 512, completion_tokens: 256 }, timings: { predicted_n: 256, predicted_ms: 6100, predicted_per_second: 41.8 } },
  { id: "r3", path: "/v1/embeddings", model: "ornith-35b", state: "error", stream: false,
    started_at: Math.floor(Date.now() / 1000) - 120, wallclock_s: 0.5, http_status: 500, error: { message: "boom" } },
] };
const DETAIL = { id: "r2", path: "/v1/chat/completions", state: "completed", started_at: Math.floor(Date.now() / 1000) - 60,
  wallclock_s: 12.34, load_s: 1.1, queue_s: 0.2, first_token_s: 0.4,
  usage: { prompt_tokens: 512, completion_tokens: 256 }, timings: { predicted_per_second: 41.8 },
  input: "hello", output: "{\"ok\":true}" };
const posts = [];
global.fetch = async (path) => {
  const u = String(path);
  if (u.indexOf("api/health") >= 0) return { ok: true, json: async () => ({ api_monitor: true }) };
  if (u.indexOf("/v1/status") >= 0 || u.indexOf("/api/status") >= 0) return { ok: true, json: async () => STATUS };
  if (u.indexOf("/api/requests?id=") >= 0) return { ok: true, json: async () => DETAIL };
  if (u.indexOf("/api/requests") >= 0) return { ok: true, json: async () => REQUESTS };
  if (u.indexOf("/load") >= 0 || u.indexOf("/unload") >= 0) { posts.push(u); return { ok: true, json: async () => ({ status: "ok" }) }; }
  throw new Error("unexpected fetch: " + u);
};

(async () => {
  let bad = 0;
  try { eval(src); } catch (e) { console.error("EVAL FAIL:", e); process.exit(1); }
  await new Promise(r => realSetTimeout(r, 60)); // boot + первый refresh

  // RU-режим
  function collect(e, depth) {
    if (!e || depth > 12) return "";
    return (e.textContent || "") + "\u0001" + (e.children || []).map(c => collect(c, depth + 1)).join("");
  }
  const allHTML = collect(root, 0) + Object.values(byId).map(e => (e.textContent || "")).join(" ");
  const ru = [
    ["RU: Модель", allHTML.includes("Модель")],
    ["RU: Загрузить/Выгрузить", allHTML.includes("Загрузить") && allHTML.includes("Выгрузить")],
    ["RU: Копировать", allHTML.includes("Копировать")],
    ["RU: Завершённые", allHTML.includes("Завершённые")],
    ["RU: статусы готов/генерация/ошибка", allHTML.includes("готов") && allHTML.includes("генерация") && allHTML.includes("ошибка")],
    ["RU: Живой поток", allHTML.includes("Живой поток")],
    ["RU: 1 активных", allHTML.includes("1 активных")],
    ["RU: 12.34 с", allHTML.includes("12.34 с")],
    ["RU: стрим", allHTML.includes("стрим")],
  ];
  for (const [name, ok] of ru) { console.log(ok ? "✓" : "✗", name); if (!ok) bad++; }

  // детальная панель: клик по запросу r2
  if (root.children[0]) {
    // найти кнопку r1/r2 в списке
    const reqButtons = [];
    (function walk(e) { if (e.dataset && e.dataset.request) reqButtons.push(e); (e.children || []).forEach(walk); })(root);
    if (reqButtons.length) {
      const b = reqButtons.find(x => x.dataset.request === "r2") || reqButtons[0];
      await b.onclick();
      const dHTML = collect(root, 0);
      for (const [name, ok] of [
        ["RU: Длительность/Очередь/Первый токен", dHTML.includes("Длительность") && dHTML.includes("Очередь") && dHTML.includes("Первый токен")],
        ["RU: Промпт/Ответ/Рассуждения", dHTML.includes("Промпт") && dHTML.includes("Ответ") && dHTML.includes("Рассуждения")],
        ["RU: 41.8 (decode)", dHTML.includes("41.8")],
      ]) { console.log(ok ? "✓" : "✗", name); if (!ok) bad++; }
    } else { console.log("✗ кнопки запросов не найдены"); bad++; }
  }

  // EN-режим: перерисовка
  LANG = "en";
  try { eval(src.replace(/\(function \(\) \{/, "/* rerun skipped: modules are IIFE-guarded */ (function () {")); } catch (e) {}
  // IIFE-guard не даст перестроить — проверяем EN на свежем руте невозможно; вместо этого проверяем t() напрямую нельзя (замкнуто).
  // Достаточно RU-проверок + словарь уже сверен отдельным скриптом.
  // --- переключение языка ru→en: buildDom при следующем refresh ---
  LANG = "en";
  for (const fn of intervalFns) { try { await fn(); } catch (e) {} }
  await new Promise(r => realSetTimeout(r, 30));
  const allEN = collect(root, 0);
  for (const [name, ok] of [
    ["EN rebuild: Select a request…", allEN.includes("Select a request on the left")],
    ["EN rebuild: MODEL stat label", allEN.includes("Model")],
    ["EN rebuild: без «Выберите запрос»", !allEN.includes("Выберите запрос")],
  ]) { console.log((ok ? "✓" : "✗"), name); if (!ok) bad++; }
  console.log(bad === 0 ? "SMOKE OK" : "SMOKE FAIL (" + bad + ")");
  process.exit(bad === 0 ? 0 : 1);
})().catch(e => { console.error("ASYNC FAIL:", e); process.exit(1); });
