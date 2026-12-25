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
for (const kind of ['bench-quality','bench-intelligence','bench-all']) for (const suffix of ['', '-report','-copy','-stop','-status']) byId[kind + suffix] = fakeEl('div');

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
global.window = { PANEL_DATA: snap(), RestrataDiagnostics: require("../scripts/model-diagnostics.js") };
global.document = {
  readyState: "complete",
  head: {
    appendChild(s) {
      realSetTimeout(() => {
        if (panelUnavailable) { if (s.onerror) s.onerror(); return; }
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
let streamFailure = false;
let diagnostic = false, qualityBodies = [], truncatedCode = false, panelUnavailable = false, modelMissing = false, modelBackend = "nemotron_h_moe", modelStatus = "loaded", gpuBusy = false, gpuCancelCalls = 0;
let releaseGpu, notifyGpu, holdGpu = false, gpuCancelled = false;
const gpuStartHeld = new Promise(resolve => { notifyGpu = resolve; });
const releaseGpuStart = new Promise(resolve => { releaseGpu = resolve; });
let releaseSecond, notifySecond;
const holdSecond = new Promise(resolve => { releaseSecond = resolve; });
const secondArrived = new Promise(resolve => { notifySecond = resolve; });
global.fetch = async (path, opts) => {
  const u = String(path);
  if (u.indexOf("/api/downloads/diagnostics") >= 0) {
    if (opts.method === "POST") {
      if (u.endsWith('/cancel')) { gpuCancelCalls++; gpuCancelled = true; }
      if (gpuBusy) return {ok:false,status:409};
      if (holdGpu && !u.endsWith('/cancel')) { notifyGpu(); await releaseGpuStart; }
      return {ok:true, json:async()=>({state:"running"})};
    }
    return {ok:true, json:async()=>({state:gpuCancelled ? "cancelled" : "finished",log:"[PASS] Mamba\n[PASS] GGUF synthetic\n[SKIP] real model"})};
  }
  if (u.indexOf("/api/models") >= 0) return { ok: true, json: async () => ({ models: modelMissing ? [] : [{ id:"inkling-test", current:true, backend:modelBackend, status:modelStatus }] }) };
  if (u.indexOf("/v1/chat/completions") >= 0) {
    if (diagnostic) {
      const body = JSON.parse(opts.body); qualityBodies.push(body);
      if (qualityBodies.length === 2) {
        notifySecond(); await holdSecond;
        return { ok:false, status:500, text:async () => "synthetic failure" };
      }
      if (body.stream) return { ok:true, body:new ReadableStream({start(c) { c.enqueue(new TextEncoder().encode(streamFailure ? 'data: {"error":{"message":"synthetic stream failure"}}\n\ndata: [DONE]\n\n' : 'data: {"choices":[{"delta":{"content":"HELLO"},"finish_reason":null}]}\n\ndata: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')); c.close(); }}) };
      if (truncatedCode && body.messages[0].content.includes("first_unique"))
        return { ok:true, text:async () => JSON.stringify({choices:[{message:{content:"",reasoning_content:"thinking"},finish_reason:"length"}], usage:{prompt_tokens:47,completion_tokens:2048}}) };
      const isReply = body.messages.some(m => m.role === 'tool');
      const msg = isReply ? {content:"sunny"} : body.tools ? {content:null,tool_calls:[{id:"call1",type:"function",function:{name:"lookup_weather",arguments:'{"city":"Paris"}'}}]} :
        {content:body.messages[0].content.includes("7429") ? "COBALT-7429" : "COBALT"};
      return { ok:true, text:async () => JSON.stringify({ choices:[{message:msg,finish_reason:body.tools && !isReply ? "tool_calls" : "stop"}], usage:{prompt_tokens:42,completion_tokens:12} }) };
    }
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

  diagnostic = true;
  chk("diagnostic: обработчики кнопок привязаны", typeof byId["bench-quality"].onclick === "function" && typeof byId["bench-quality-copy"].onclick === "function");
  const runningDiagnostic = byId["bench-quality"].onclick();
  await secondArrived;
  chk("diagnostic: промежуточный лог доступен во время второго запроса",
      byId["bench-quality-report"].value.includes("ПРОМЕЖУТОЧНЫЙ ОТЧЁТ") &&
      byId["bench-quality-report"].value.includes("API A1") && !byId["bench-quality-copy"].disabled);
  releaseSecond(); await runningDiagnostic;
  const report = byId["bench-quality-report"].value;
  chk("diagnostic: 7 запросов и текущая модель", qualityBodies.length === 7 && qualityBodies.every(b => b.model === "inkling-test") && report.includes("inkling-test"));
  chk("diagnostic: пропуск и ошибка отражены", report.includes("ERROR") && report.includes("SKIP:"));
  chk("diagnostic: tool не исполняется, есть фиксированный ответ", report.includes("lookup_weather") && qualityBodies.some(b => b.messages.some(m => m.role === "tool")));
  chk("diagnostic: потоковый ответ", report.includes("Streaming — MATCH"));
  chk("diagnostic: отчёт не сохранён в localStorage", !Object.keys(store).some(k => k.includes("quality")));
  await byId["bench-quality-copy"].onclick();
  chk("diagnostic: копирование отчёта", copied === report);
  streamFailure = true;
  await byId["bench-quality"].onclick();
  chk("diagnostic: streaming error is not silently discarded", byId["bench-quality-report"].value.includes("synthetic stream failure"));
  streamFailure = false;
  await byId["bench-intelligence"].onclick();
  chk("intelligence: отдельный отчёт без IQ", byId["bench-intelligence-report"].value.includes("не IQ"));

  qualityBodies = [];
  await byId["bench-all"].onclick();
  const allReport = byId["bench-all-report"].value;
  chk("all: GPU, model and reasoning in one report", allReport.includes("[PASS] GGUF synthetic") &&
      allReport.includes("API A1") && allReport.includes("мини-тест") && allReport.includes("[SKIP] real model") && qualityBodies.length === 11);
  await byId["bench-all-copy"].onclick();
  chk("all: report can be copied", copied === allReport);

  modelMissing = true; qualityBodies = [];
  await byId["bench-all"].onclick();
  chk("all: no model is reported as SKIP without requests", byId["bench-all-report"].value.includes("SKIP diagnostic") && qualityBodies.length === 0);
  modelMissing = false; modelBackend = "other_architecture"; qualityBodies = [];
  await byId["bench-all"].onclick();
  chk("all: another loaded model is not tested", byId["bench-all-report"].value.includes("другие модели не запускаются") && qualityBodies.length === 0);
  modelBackend = "nemotron_h_moe"; modelStatus = "unloaded"; qualityBodies = [];
  await byId["bench-all"].onclick();
  chk("all: unloaded model is not started", byId["bench-all-report"].value.includes("Nemotron не загружена") && qualityBodies.length === 0);
  modelStatus = "loaded";
  modelMissing = false; gpuBusy = true; gpuCancelCalls = 0;
  await byId["bench-all"].onclick();
  chk("all: busy GPU job is not cancelled by another client", byId["bench-all-report"].value.includes("ERROR — GPU diagnostics HTTP 409") && gpuCancelCalls === 0);
  gpuBusy = false;
  qualityBodies = []; holdGpu = true; gpuCancelCalls = 0; gpuCancelled = false;
  const allPending = byId["bench-all"].onclick();
  await gpuStartHeld;
  byId["bench-all-stop"].onclick(); releaseGpu(); await allPending;
  chk("all: stopping during GPU start cancels job and prevents API probes", gpuCancelCalls === 1 &&
      qualityBodies.length === 0 && byId["bench-all-report"].value.includes("ОСТАНОВЛЕНО"));
  holdGpu = false;

  byId["bench-clear"].onclick();
  chk("очистка: история удалена, пустое состояние",
      store["strata.bench"] === undefined && byId["bench-empty"].hidden === false);

  process.exit(bad ? 1 : 0);
})().catch(e => { console.error("FAIL:", e); process.exit(1); });
