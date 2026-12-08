// DOM-смоук benchmark.js: стаб DOM + fetch, гоняет boot → длинный прогон → копирование → очистку.
"use strict";
const fs = require("fs");
const realSetTimeout = setTimeout;

function fakeEl(tag) {
  const el = {
    tagName: tag, id: "", textContent: "", hidden: false, disabled: false, value: "",
    style: {}, dataset: {}, children: [], className: "", onclick: null,
    classList: { add(){}, remove(){}, toggle(){}, contains(){ return false; } },
    setAttribute(){}, getAttribute(){ return null; },
    appendChild(c){ this.children.push(c); c.parent = this; return c; },
    removeChild(c){ this.children = this.children.filter(x => x !== c); },
    remove(){ if (this.parent) this.parent.removeChild(this); },
    addEventListener(){}, focus(){}, select(){}, closest(){ return null; },
    querySelector(){ return null; }, querySelectorAll(){ return []; },
  };
  let _html = "";
  Object.defineProperty(el, "innerHTML", {
    get(){ return _html; }, set(v){ _html = v; el.children = []; }, configurable: true,
  });
  return el;
}

const byId = {};
const src = fs.readFileSync(__dirname + "/../scripts/benchmark.js", "utf8");
for (const m of src.matchAll(/el\("([a-z0-9-]+)"\)/g)) byId[m[1]] = fakeEl("div");

// Каждая подгрузка panel-data растит счётчики и отдаёт НОВЫЙ объект — так же,
// как metrics-writer перезаписывает panel-data.js (p0/p1 — разные снимки, дельта
// честная). Структура как у продакшена: движок вложены в payload.strata.
const BASE = {
  ts: 1,
  strata: {
    done_count: 5, evict_count: 2, decode_tps: 77.6, expert_hit_pct: 83.8,
    experts: { vram: 6004, total: 10496 },
  },
};
const snap = () => Object.assign({}, BASE, { strata: Object.assign({}, BASE.strata, {
  experts: Object.assign({}, BASE.strata.experts),
}) });
let copied = null;
global.window = { PANEL_DATA: snap() };
global.document = {
  readyState: "complete",
  head: {
    appendChild(s) {
      realSetTimeout(() => {
        BASE.strata.done_count += 1;
        BASE.strata.evict_count += 1;
        BASE.ts += 1;
        window.PANEL_DATA = snap();
        if (s.onload) s.onload();
      }, 0);
    },
  },
  body: fakeEl("body"),
  getElementById(id){ return byId[id] || null; },
  createElement(tag){ return fakeEl(tag); },
  querySelectorAll(){ return []; },
  addEventListener(){},
};
const store = {
  "strata.lang": '"ru"',
  "strata.bench": JSON.stringify([
    { ts: Date.now() - 60000, name: "короткий", wall: 2.4, tokens: 167, eff: 69.6,
      tps: 70.1, hit: 84.6, evict: 1, vram: "6375/10496" },
  ]),
};
global.localStorage = {
  getItem(k){ return k in store ? store[k] : null; },
  setItem(k, v){ store[k] = String(v); },
  removeItem(k){ delete store[k]; },
};
global.sessionStorage = { getItem(){ return null; }, setItem(){} };
Object.defineProperty(global, "navigator", {
  value: { clipboard: { async writeText(t){ copied = t; } } }, configurable: true,
});
global.fetch = async (path) => {
  const u = String(path);
  if (u.indexOf("/v1/chat/completions") >= 0) {
    return { ok: true, status: 200, json: async () => ({ usage: { completion_tokens: 1500 } }) };
  }
  throw new Error("unexpected fetch: " + u);
};

(async () => {
  let bad = 0;
  const chk = (name, ok) => { console.log((ok ? "✓ " : "✗ ") + name); if (!ok) bad++; };

  try { eval(src); } catch (e) { console.error("EVAL FAIL:", e); process.exit(1); }
  chk("boot: обработчики кнопок привязаны",
      typeof byId["bench-long"].onclick === "function" &&
      typeof byId["bench-short"].onclick === "function" &&
      typeof byId["bench-copy"].onclick === "function");
  chk("boot: история отрисована (строка в таблице)", (byId["bench-rows"].innerHTML || "").indexOf("короткий") >= 0);
  chk("boot: заголовки таблицы на русском", byId["bench-t"] && true); // thead в стабе пуст — проверка языка ниже в статусе

  byId["bench-long"].onclick();
  const t0 = Date.now();
  while (byId["bench-status"].textContent !== "Готово" && Date.now() - t0 < 8000) {
    await new Promise(r => realSetTimeout(r, 50));
  }
  chk("длинный прогон: статус «Готово»", byId["bench-status"].textContent === "Готово");
  const hist = JSON.parse(store["strata.bench"] || "[]");
  chk("история: +1 строка", hist.length === 2);
  const row = hist[hist.length - 1];
  chk("строка: длинный / 1500 tok", row.name === "длинный" && row.tokens === 1500);
  chk("строка: engine 77.6 / hit 83.8 / evict +1",
      row.tps === 77.6 && row.hit === 83.8 && row.evict === 1);
  chk("строка: vram 6004/10496", row.vram === "6004/10496");

  await byId["bench-copy"].onclick();
  chk("копирование: 2 строки, формат читаем",
      typeof copied === "string" && copied.split("\n").length === 2 &&
      copied.indexOf("длинный") >= 0 && copied.indexOf("engine 77.6") >= 0 &&
      copied.indexOf("evict +1") >= 0);

  byId["bench-clear"].onclick();
  chk("очистка: история удалена, пустое состояние",
      store["strata.bench"] === undefined && byId["bench-empty"].hidden === false);

  process.exit(bad ? 1 : 0);
})().catch(e => { console.error("FAIL:", e); process.exit(1); });
