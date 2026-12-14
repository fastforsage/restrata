// DOM-смоук panel.js: стабильный stub, гоняет init/render на синтетике сервера
// (в т.ч. новые поля history: time/finish/duration_s/decode_tok_s/hit_rate).
"use strict";
const fs = require("fs");

function fakeEl(id) {
  const el = {
    id, innerHTML: "", textContent: "", style: {}, children: [], dataset: {},
    classList: { add(){}, remove(){}, toggle(){}, contains(){ return false; } },
    setAttribute(){}, appendChild(c){ this.children.push(c); return c; }, removeChild(){},
    addEventListener(){}, removeEventListener(){}, focus(){}, onclick: null,
    getAttribute(){ return null; },
    querySelector(){ return null; }, querySelectorAll(){ return []; },
  };
  return el;
}
const byId = {};
const documentStub = {
  readyState: "complete",
  body: fakeEl("body"), head: fakeEl("head"),
  getElementById(id) { return byId[id] || null; },
  createElement(tag) {
    const el = fakeEl(tag);
    if (tag === "script") el.remove = () => {};
    Object.defineProperty(el, "id", { set(v) { el._id = v; byId[v] = el; }, get() { return el._id || ""; }, configurable: true });
    return el;
  },
  querySelector(sel) {
    if (sel === "main") return fakeEl("main");
    if (sel === ".st-tabs") return fakeEl("tabs");
    return null;
  },
  querySelectorAll() { return []; },
  addEventListener(){},
};
// все id, которые панель ищет через el(), существуют заранее
const src = fs.readFileSync(__dirname + "/../scripts/panel.js", "utf8");
for (const m of src.matchAll(/el\("([a-z0-9-]+)"\)/g)) byId[m[1]] = fakeEl(m[1]);
for (const m of src.matchAll(/id\\?="([a-z0-9-]+)"/g)) if (!byId[m[1]]) byId[m[1]] = fakeEl(m[1]);
byId["restrata-panel"] = null; // init должен пройти build()

const timers = [];
global.window = { StrataI18n: { lang: "ru" }, PANEL_DATA: undefined };
global.document = documentStub;
global.localStorage = { getItem(){ return null; }, setItem(){}, removeItem(){} };
global.sessionStorage = { getItem(){ return null; }, setItem(){} };
global.fetch = async () => { throw new Error("no network in smoke test"); };
global.setInterval = (fn, ms) => { timers.push(fn); return timers.length; };
global.clearInterval = () => {};
const realSetTimeout = setTimeout;
global.setTimeout = (fn, ms) => realSetTimeout(fn, ms || 0);
global.clearTimeout = () => {};
global.scriptRef = null;

let renders = 0;
const errors = [];
try {
  eval(src);
} catch (e) {
  console.error("EVAL FAIL:", e);
  process.exit(1);
}

// синтетика: /metrics-пейлоад (нативный сервер) + PANEL_DATA (metrics-writer)
const METRICS = {
  ts: 1,
  state: { state: "generating", temp: [60], generated_n: 128, total_n: 256 },
  engine: { ctx_used: 1024, ctx_total: 8192, vmlck_gib: 12.5, vmswap_gib: 0.02 },
  requests: [
    { time: 1732972800, finish: "stop", duration_s: 12.34, prompt_tokens: 512, reused: 448, output_tokens: 256, decode_tok_s: 41.8, hit_rate: 0.96 },
    { time: 1732972500, finish: "length", duration_s: 30.0, prompt_tokens: 300, reused: 0, output_tokens: 512, decode_tok_s: 38.2, hit_rate: 0.0 },
    { time: 1732972000, finish: "error", duration_s: 1.2, prompt_tokens: 100, reused: 0, output_tokens: 0, decode_tok_s: null, hit_rate: null },
    { time: 1732971900, finish: "cancel", duration_s: 3.3, prompt_tokens: 200, reused: 190, output_tokens: 10, decode_tok_s: 35.0, hit_rate: 0.95 },
    { time: 1732971000, finish: "disconnect", duration_s: 5.0, prompt_tokens: 150, reused: 150, output_tokens: 0, decode_tok_s: null, hit_rate: 1.0 },
    { time: 1732970500, finish: "timeout", duration_s: 120.0, prompt_tokens: 999, reused: 0, output_tokens: 100, decode_tok_s: 12.5, hit_rate: 0.4 },
  ],
  hardware: { gpu_temp: 61, gpu_power: 280 },
  gpu: [{ temp_c: 61, temp2_c: 68, temp3_c: 64, gpu_util: 95, gpu_power: 280, gpu_power_limit: 300, link_speed: "16.0 GT/s", link_width: "x16" }],
  host: { ram_total_gib: 64, ram_avail_gib: 20, loadavg: 4.2, load_1m: 4.2 },
  cpu: { total_pct: 22, cores_pct: [10, 20, 90, 5], threads: 16, model: "AMD Ryzen 7 7700" },
  strata: { experts: { vram: 20.4, ram: 3.1, total: 47, disk: 0 }, ctx_used: 1024, ctx_total: 8192, vmlck_gib: 12.5, vmswap_gib: 0.02 },
  disks: [{ dev: "nvme0n1", r_mibs: 210.5, w_mibs: 12.1, r_iops: 9000, w_iops: 900, util_pct: 42 }],
  fans: { gpu: [{ chip: "amdgpu", fans: [{ fan: "fan1", pwm: 128, rpm: 2400, mode: "auto" }] }], board: [{ chip: "nct6775", fans: [{ fan: "CH1", pwm: 90, rpm: 1100, mode: "auto" }] }] },
  fan_curve: [[40, 30], [60, 50], [80, 100]],
  expert_hit_pct: 94.5,
};
const PANEL_DATA = {
  ts: 2,
  gpu: [{ temp_c: 61, temp2_c: 68, temp3_c: 64 }],
  strata: { experts: { vram: 20.4, ram: 3.1, total: 47, disk: 0 }, vmlck_gib: 12.5, vmswap_gib: 0.02,
    decode_tps: 77.9, prefill_tps: 288.1, done_count: 42, expert_hit_pct: 81.9, expert_gib: 0.00179,
    last_gen_toks: 1500, last_gen_s: 20.4, loaded: true, model: "ornith-35b", max_context: 32768 },
  host: { ram_total_gib: 64, ram_avail_gib: 20, loadavg: 4.2 },
  cpu: { total_pct: 22, cores_pct: [10, 20, 90, 5], threads: 16, model: "AMD Ryzen 7 7700" },
  disks: [{ dev: "nvme0n1", r_mibs: 210.5, w_mibs: 12.1, r_iops: 9000, w_iops: 900, util_pct: 42 }],
  fans: { gpu: [{ chip: "amdgpu", fans: [{ fan: "fan1", pwm: 128, rpm: 2400, mode: "auto" }] }], board: [{ chip: "nct6775", fans: [{ fan: "CH1", pwm: 90, rpm: 1100, mode: "auto" }] }] },
  fan_curve: [[40, 30], [60, 50], [80, 100]],
};

// renderMetrics вызывается из pollMetrics через fetch — прокидываем напрямую через внутренние функции нельзя,
// поэтому дергаем таймеры: pollMetrics ош Paradise (fetch выбросит), pollPanel загрузит script-стаб.
// Проще: вызываем render через globals, которые панель оставляет? Панель не экспортирует —
// вместо этого эмулируем успешный poll: подменяем fetch.
let M = null, D = null;
const MODELS_PAYLOAD = {
  current: "ornith-35b",
  models: [
    { id: "ornith-35b", display_name: "Ornith 35B A3B", backend: "mlx", quantization: "4bit", params_total: 35e9, params_active: 3e9, context: 32768, multimodal: false, size_label: "23 GiB", status: "loaded", current: true },
    { id: "qwen-8b", display_name: "Qwen3 8B", backend: "mlx", quantization: "8bit", params_total: 8e9, context: 16384, multimodal: true, size_label: "9 GiB", status: "available", current: false },
    { id: "broken-1b", display_name: "Broken 1B", backend: "gguf", params_total: 1e9, status: "unavailable", problem: "no engine here runs a 'gguf' model", current: false },
  ],
};
const posts = [];
let unloadBusy = true;
global.fetch = async (url, opts) => {
  const u = String(url);
  if (u.indexOf("api/models/load") >= 0 || u.indexOf("api/models/unload") >= 0) {
    posts.push({ url: u, body: opts && JSON.parse(opts.body) });
    if (u.indexOf("api/models/unload") >= 0 && unloadBusy) { unloadBusy = false; return { ok: false, status: 409, json: async () => ({ status: "busy" }) }; }
    if (!opts || !opts.body) return { ok: false, status: 400, json: async () => ({ error: { message: "send {\"model\": \"<name>\"}; GET /api/models lists the names" } }) };
    if (u.indexOf("api/models/load") >= 0) { MODELS_PAYLOAD.models[1].status = "loaded"; MODELS_PAYLOAD.current = "qwen-8b"; }
    else { MODELS_PAYLOAD.models[0].status = "unloaded"; MODELS_PAYLOAD.current = ""; }
    return { ok: true, json: async () => ({ ok: true }) };
  }
  if (u.indexOf("api/models") >= 0) return { ok: true, json: async () => MODELS_PAYLOAD };
  if (u.indexOf("metrics") >= 0) return { ok: true, json: async () => METRICS };
  throw new Error("unexpected fetch: " + url);
};
global.__posts = posts;
global.__MODELS_PAYLOAD = MODELS_PAYLOAD;
// перезапуск опроса: таймеры уже зарегистрированы
Promise.resolve().then(async () => {
  for (const fn of timers) { try { await fn(); } catch (e) { errors.push("timer: " + (e && e.message)); } }
  window.PANEL_DATA = PANEL_DATA;
  // pollPanel: скриптовый тег — эмулируем загрузку через onload
  const doc = global.document;
  const realCreate = doc.createElement;
  doc.createElement = (tag) => {
    const el = realCreate(tag);
    if (tag === "script") {
      realSetTimeout(() => { window.PANEL_DATA = PANEL_DATA; if (el.onload) el.onload(); }, 0);
    }
    return el;
  };
  for (const fn of timers) { try { await fn(); } catch (e) { errors.push("timer2: " + (e && e.message)); } }
  await new Promise(r => realSetTimeout(r, 150));

  // Проверки
  const mstate = byId["rp-mstate"];
  if (mstate && (mstate.innerHTML || mstate.textContent)) console.log("mstate:", mstate.innerHTML || mstate.textContent);
  const reqs = byId["rp-reqs"] && byId["rp-reqs"].innerHTML;
  if (!reqs) { console.error("FAIL: rp-reqs пуст"); process.exit(1); }
  const checks = [
    ["Готово", reqs.includes("Готово")], ["Лимит ток.", reqs.includes("Лимит ток.")],
    ["Ошибка/finish error", reqs.includes("Ошибка")], ["Остановлен", reqs.includes("Остановлен")],
    ["Соединение закрыто", reqs.includes("Соединение закрыто")], ["Таймаут", reqs.includes("Таймаут")],
    ["41,8 (decode)", reqs.includes("41,8")], ["12,3 (длит.)", reqs.includes("12,3")],
    ["96.0% (hit)", reqs.includes("96.0%")], ["нет undefined", reqs.indexOf("undefined") < 0],
    ["нет NaN", reqs.indexOf("NaN") < 0],
  ];
  let bad = 0;
  for (const [name, ok] of checks) { console.log((ok ? "✓" : "✗"), name); if (!ok) bad++; }
  // RU-локаль карточек
  function collectHTML(e, depth) {
    if (!e || depth > 5) return "";
    return (e.innerHTML || "") + (e.children || []).map(c => collectHTML(c, depth + 1)).join("");
  }
  const panelHTML = byId["restrata-panel"] ? byId["restrata-panel"].innerHTML
    : Object.values(byId).filter(Boolean).map(e => collectHTML(e, 0)).join("");
  for (const [name, ok] of [
    ["RU: Состояние модели", panelHTML.includes("Состояние модели")],
    ["RU: Скорость", panelHTML.includes("Скорость")],
    ["RU: Диск (чтение)", panelHTML.includes("Диск (чтение)")],
    ["RU: Турбина GPU", panelHTML.includes("Турбина GPU")],
    ["RU: нет «Decode» в EN", !/>Decode</.test(panelHTML)],
    ["RU: нет «Requests» в EN", !/>Requests</.test(panelHTML)],
  ]) { console.log((ok ? "✓" : "✗"), name); if (!ok) bad++; }
  // hero Throughput + сегмент-бар «где живут эксперты» (в духе майа-дашборда)
  const heroEl = byId["rp-speed"], expEl = byId["rp-exp"];
  const heroHTML = heroEl ? heroEl.innerHTML : "";
  const expHTML = expEl ? expEl.innerHTML : "";
  for (const [name, ok] of [
    ["hero: число 77,9 (decode done-строки)", heroHTML.includes("77,9")],
    ["hero: prefill 288,1", heroHTML.includes("288,1")],
    ["hero: RU «decode · последний запрос»", heroHTML.includes("последний запрос")],
    ["hero: RU «Время на токен»", heroHTML.includes("Время на токен")],
    ["hero: статус Готова · ornith-35b • 32K ctx", heroHTML.includes("Готова · ornith-35b") && heroHTML.includes("32K ctx")],
    ["hero: последний ответ 1500 ток • 20,4 с",
      /последний ответ/.test(heroHTML) && /1[\s\u00A0]?500/.test(heroHTML) && heroHTML.includes("20,4")],
    ["hero: Time per token 12,8 ms", heroHTML.includes("12,8 ms")],
    ["hero: hit 81,9%", heroHTML.includes("81,9%")],
    ["hero: нет EN «last request»", !heroHTML.includes("last request")],
    ["stack: сегмент-бар rp-stack", expHTML.includes("rp-stack")],
    ["stack: три сегмента", (expHTML.match(/<i class="s-/g) || []).length === 3],
    ["stack: легенда GiB", expHTML.includes("GiB")],
    ["stack: метки VRAM/RAM/SSD", expHTML.includes("VRAM") && expHTML.includes("RAM") && expHTML.includes("SSD")],
  ]) { console.log((ok ? "✓" : "✗"), name); if (!ok) bad++; }
  // Live-скорость во время генерации/чтения не должна перекрываться старым done.
  METRICS.live = { state: "generating", tok_s: 51.3, prefill_tok_s_mean: 150.2 };
  timers[0]();
  await new Promise(r => realSetTimeout(r, 30));
  let liveHTML = byId["rp-speed"].innerHTML;
  let liveOK = liveHTML.includes("51,3") && !liveHTML.includes("77,9");
  console.log(liveOK ? "✓" : "✗", "live decode не заменяется предыдущим запросом");
  if (!liveOK) bad++;
  METRICS.live = { state: "reading", prefill_tok_s_mean: 234.5 };
  timers[0]();
  await new Promise(r => realSetTimeout(r, 30));
  liveHTML = byId["rp-speed"].innerHTML;
  liveOK = liveHTML.includes("235") && !liveHTML.includes("77,9");
  console.log(liveOK ? "✓" : "✗", "live prefill не заменяется предыдущим запросом");
  if (!liveOK) bad++;
  METRICS.live = { state: "idle" };
  timers[0]();
  await new Promise(r => realSetTimeout(r, 30));
  liveOK = byId["rp-speed"].innerHTML.includes("77,9");
  console.log(liveOK ? "✓" : "✗", "после завершения показывается последний запрос");
  if (!liveOK) bad++;
  if (errors.length) { console.log("timer errors:", errors); bad += errors.length; }
  // --- менеджер моделей ---
  const modelsHTML = collectHTML(byId["rp-models"], 0);
  const mchecks = [
    ["карточка Модели: заголовок RU", panelHTML.includes("Модели")],
    ["loaded: В памяти", modelsHTML.includes("В памяти")],
    ["available: Доступна + кнопка Загрузить", modelsHTML.includes("Доступна") && modelsHTML.includes("Загрузить")],
    ["unavailable: Недоступна + причина RU", modelsHTML.includes("Недоступна") && modelsHTML.includes("нет движка для backend «gguf»")],
    ["params 35,0B (RU fmt)", modelsHTML.includes("35,0B")],
    ["ctx 32k", modelsHTML.includes("32k")],
    ["current ●", modelsHTML.includes("●")],
    ["нет EN статусов", !/(>Loaded<|>Available<)/.test(modelsHTML)],
  ];
  for (const [name, ok] of mchecks) { console.log((ok ? "✓" : "✗"), name); if (!ok) bad++; }
  // клик по «Загрузить» qwen-8b → POST /api/models/load {model}
  const rootEl = byId["rp-models"];
  if (rootEl && rootEl.onclick) {
    const btn = { getAttribute: (a) => (a === "data-load" ? "qwen-8b" : null), parentNode: null };
    await rootEl.onclick({ target: btn });
    const p1 = global.__posts.find(x => x.url.indexOf("api/models/load") >= 0);
    const ok1 = !!p1 && p1.body && p1.body.model === "qwen-8b";
    console.log(ok1 ? "✓" : "✗", "click Load → POST /api/models/load {model:qwen-8b}", p1 ? JSON.stringify(p1.body) : "");
    if (!ok1) bad++;
    // error-path: POST unload → 409 busy → RU-нот в rp-models-note
    await new Promise(r => realSetTimeout(r, 30)); // дождаться завершения первой цепочки
    rootEl.onclick({ target: { getAttribute: (a) => (a === "data-unload" ? "ornith-35b" : null), parentNode: null } });
    await new Promise(r => realSetTimeout(r, 30));
    const note = byId["rp-models-note"] && byId["rp-models-note"].textContent || "";
    const okBusy = note.indexOf("движок занят") >= 0;
    console.log(okBusy ? "✓" : "✗", "409 busy → RU-нот:", JSON.stringify(note));
    if (!okBusy) bad++;
  } else { console.log("✗ нет обработчика onclick у rp-models"); bad++; }
  // --- переключение языка ru→en: статический DOM должен пересобраться ---
  global.window.StrataI18n.lang = "en";
  for (const fn of timers) { try { await fn(); } catch (e) {} }
  await new Promise(r => realSetTimeout(r, 50));
  const curEl = global.document.getElementById("restrata-panel");
  console.log("DBG curEl:", curEl ? ("len=" + (curEl.innerHTML || "").length) : "null", "| lang:", global.window.StrataI18n.lang);
  const panelEN = collectHTML(curEl, 0);
  for (const [name, ok] of [
    ["EN rebuild: Model state", panelEN.includes("Model state")],
    ["EN rebuild: без «Состояние модели»", !panelEN.includes("Состояние модели")],
    ["EN rebuild: Models card", panelEN.includes("Models")],
  ]) { console.log((ok ? "✓" : "✗"), name); if (!ok) bad++; }
  console.log(bad === 0 ? "SMOKE OK" : "SMOKE FAIL (" + bad + ")");
  process.exit(bad === 0 ? 0 : 1);
}).catch(e => { console.error("ASYNC FAIL:", e); process.exit(1); });
