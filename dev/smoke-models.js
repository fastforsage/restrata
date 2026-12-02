// DOM-смоук restrata-models.js: стаб DOM + /api/models; рендер карточек, клик Load → POST, RU-перевод проблем.
"use strict";
const fs = require("fs");
const realSetTimeout = setTimeout;
function fakeEl(tag) {
  const el = { tagName: tag, id: "", textContent: "", hidden: false, style: {}, dataset: {}, children: [], className: "",
    classList: { add(){}, remove(){}, toggle(){}, contains(){ return false; } },
    setAttribute(name, val) { if (name === "id") byId[val] = el; else if (String(name).indexOf("dataset.") === 0) el.dataset[String(name).slice(8)] = val; },
    getAttribute(){ return null; },
    appendChild(c){ this.children.push(c); return c; },
    addEventListener(type, fn) { (el._h = el._h || {})[type] = fn; },
    removeEventListener(){}, focus(){}, closest(sel) { return null; },
    querySelector(){ return null; }, querySelectorAll(){ return []; }, onclick: null };
  return el;
}
const byId = {};
for (const id of ["models-list", "models-note", "models-refresh", "view-models"]) byId[id] = fakeEl("div");
byId["models-list"].closest = () => null;
const src = fs.readFileSync(__dirname + "/../scripts/restrata-models.js", "utf8");
global.window = { StrataI18n: { lang: "ru", tr: (k, en, vars) => {
  const RU = { "models.st.unavailable": "недоступна", "models.st.available": "доступна", "models.st.loaded": "в памяти",
    "models.load": "Загрузить", "models.unload": "Выгрузить", "models.empty": "Модели не найдены — каталог моделей смонтирован?",
    "models.chip.ctx": "ctx {c}", "models.chip.mm": "мультимодальная", "models.est.vram": "≈{v} GiB VRAM", "models.est.ram": "≈{r} GiB RAM", "models.current": "текущая" };
  let s = (k in RU) ? RU[k] : en;
  if (vars) for (const [k2, v2] of Object.entries(vars)) s = s.replace("{" + k2 + "}", String(v2));
  return s;
} } };
global.document = { getElementById: (id) => byId[id] || null, addEventListener(){}, hidden: false };
global.sessionStorage = { getItem(){ return null; } };
global.localStorage = { getItem(){ return null; } };
global.setInterval = () => 1;
const posts = [];
let PAYLOAD = { current: "m1", models: [
  { id: "m1", display_name: "Ornith 35B", status: "loaded", current: true, params_total: 35e9, params_active: 3e9, quantization: "4bit", context: 32768, size_label: "23 GiB", vram_gb: { least: 12, full: 20 }, ram_gb: 24 },
  { id: "m2", display_name: "Broken 1B", status: "unavailable", problem: "no engine here runs a 'gguf' model" },
  { id: "m3", display_name: "Qwen 8B", status: "available" },
] };
global.fetch = async (u, opts) => {
  const url = String(u);
  if (url.indexOf("api/models/load") >= 0) { posts.push({ url, body: opts && JSON.parse(opts.body) }); PAYLOAD.models[2].status = "loaded"; return { ok: true, json: async () => ({ status: "loaded" }) }; }
  if (url.indexOf("api/models") >= 0) return { ok: true, json: async () => PAYLOAD };
  throw new Error("unexpected: " + url);
};
(async () => {
  let bad = 0;
  try { eval(src); } catch (e) { console.error("EVAL FAIL:", e); process.exit(1); }
  await new Promise(r => realSetTimeout(r, 30));
  const html = byId["models-list"].innerHTML;
  for (const [name, ok] of [
    ["RU: в памяти", html.includes("в памяти")],
    ["RU: доступна + Загрузить", html.includes("доступна") && html.includes("Загрузить")],
    ["RU: недоступна + причина", html.includes("недоступна") && html.includes("нет движка для backend «gguf»")],
    ["params 35B · A3B", html.includes("35B") && html.includes("A3B")],
    ["ctx 32k", html.includes("ctx 32k")],
    ["VRAM 12–20", html.includes("12–20")],
    ["current чип", html.includes("текущая")],
    ["нет EN статусов", !/(>loaded<|>available<)/.test(html)],
  ]) { console.log(ok ? "✓" : "✗", name); if (!ok) bad++; }
  // клик Load по m3
  const h3 = byId["models-list"]._h.click;
  if (h3) {
    const btn = { getAttribute: (a) => (a === "data-load" ? "m3" : null), parentNode: null };
    await h3({ target: btn });
    const p = posts.find(x => x.url.indexOf("api/models/load") >= 0);
    const okP = !!p && p.body && p.body.model === "m3";
    console.log(okP ? "✓" : "✗", "клик Load → POST {model:m3}");
    if (!okP) bad++;
  } else console.log("✗ нет click-обработчика"), bad++;
  console.log(bad === 0 ? "SMOKE OK" : "SMOKE FAIL (" + bad + ")");
  process.exit(bad ? 1 : 0);
})().catch(e => { console.error("ASYNC FAIL:", e); process.exit(1); });
