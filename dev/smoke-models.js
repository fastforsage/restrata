// DOM-смоук restrata-models.js: стаб DOM + /api/models + /api/downloads; рендер карточек,
// клик Load → POST, RU-перевод проблем, VRAM-оценки, пресеты/старт/отмена качалки.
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
for (const id of ["models-list", "models-note", "models-refresh", "view-models",
  "dl-card", "dl-presets", "dl-progress", "dl-bar", "dl-status", "dl-name", "dl-msg",
  "dl-cancel", "dl-custom-start", "dl-repo", "dl-file", "dl-disk", "dl-desc"]) byId[id] = fakeEl("div");
byId["dl-cancel"].hidden = false;
byId["dl-disk"].hidden = true;              // в разметке скрыт до первого опроса
byId["dl-desc"].hidden = true;              // описание пресета — только после выбора
byId["models-list"].closest = () => null;
let confirms = 0;
global.confirm = () => { confirms++; return true; };
const src = fs.readFileSync(__dirname + "/../scripts/restrata-models.js", "utf8");
global.window = { StrataI18n: { lang: "ru", tr: (k, en, vars) => {
  const RU = { "models.st.unavailable": "недоступна", "models.st.available": "доступна", "models.st.loaded": "в памяти",
    "models.load": "Загрузить", "models.unload": "Выгрузить", "models.empty": "Модели не найдены — каталог моделей смонтирован?",
    "models.chip.ctx": "ctx {c}", "models.chip.mm": "мультимодальная", "models.est.vram": "≈{v} GiB VRAM",
    "models.est.vramleast": "от ≈{v} GiB VRAM", "models.est.ram": "≈{r} GiB весов в RAM", "models.current": "текущая",
    "dl.done": "готово", "dl.checking": "проверяю sha256…", "dl.cancelled": "отменено", "dl.failed": "не удалось",
    "dl.needrepo": "Выберите пресет или укажите репозиторий org/repo и имя .gguf файла.",
    "dl.unavailable": "Сервис скачивания недоступен — выполните ./manage.sh restart.",
    "dl.pollerror": "Не удалось получить статус скачивания; повторяю. Загрузка может продолжаться.",
    "dl.displayerror": "Статус скачивания получен, но не удалось его отобразить.",
    "dl.disk": "Свободно {free} GB из {total} GB",
    "dl.left": "осталось {v}",
    "dl.desc.repo": "Репозиторий", "dl.desc.need": "Нужно места", "dl.desc.note": "Описание",
    "dl.th.name": "Название", "dl.th.base": "Базовая модель", "dl.th.quant": "Квант", "dl.th.size": "Размер", "dl.th.ctx": "Контекст",
    "dl.th.speed": "Скорость, ток/с", "dl.th.mtp": "MTP", "dl.th.ru": "Русский", "dl.th.purpose": "Назначение",
    "dl.purpose.universal": "универсал", "dl.purpose.multilingual": "мультиязык", "dl.purpose.coder-agent": "кодер-агент",
    "dl.purpose.coder": "кодер", "dl.downloaded": "скачана", "dl.already": "Модель уже скачана",
    "dl.preset.ornith": "4–6 bit + MTP, по умолчанию", "dl.preset.gemma4": "RL-агент + MTP",
    "dl.switching": "Переключаю…",
    "models.desc.title": "Описание модели", "models.desc.id": "Идентификатор",
    "models.desc.file": "Файл", "models.desc.path": "Путь", "models.desc.status": "Статус",
    "models.delete": "Удалить",
    "models.delete.confirm": "Удалить модель «{name}»? Файл и конфиг будут удалены безвозвратно.",
    "models.deleted": "Модель «{name}» удалена",
    "models.fail.delete": "Не удалось удалить — {msg}" };
  let s = (k in RU) ? RU[k] : en;
  if (vars) for (const [k2, v2] of Object.entries(vars)) s = s.replace("{" + k2 + "}", String(v2));
  return s;
} } };
global.location = { protocol: "http:", hostname: "127.0.0.1" };
global.document = { getElementById: (id) => byId[id] || null, hidden: false,
  addEventListener(type, fn) { (global.document._h = global.document._h || {})[type] = fn; } };
global.sessionStorage = { getItem(){ return null; } };
global.localStorage = { getItem(){ return null; } };
const intervals = [];
global.setInterval = (fn, ms) => { intervals.push({fn, ms}); return intervals.length; };
const posts = [];
let PAYLOAD = { current: "m1", models: [
  { id: "m1", display_name: "Ornith 35B", status: "loaded", current: true, params_total: 35e9, params_active: 3e9, quantization: "4bit", context: 32768, size_label: "23 GiB", vram_gb: { least: 12, all: 20 }, ram_gb: 24,
    path: "/models/Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf", config: "/work/strata-ornith.json", backend: "qwen4exp" },
  { id: "m2", display_name: "Broken 1B", status: "unavailable", problem: "no engine here runs a 'gguf' model",
    path: "/models/flint-v1.1-Q4_K_M.gguf", config: "/work/strata-broken.json" },
  { id: "ink-agent", display_name: "Inkling CodingAgent Q4", status: "available", path: "/models/Inkling-2-Mini-Abliterated-ShortThink-V2.1-CodingAgent-UD-Q4_K_XL.gguf", backend: "inkling2" },
  { id: "nemotron", display_name: "Nemotron", status: "available", path: "/models/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-Q4_0.gguf", backend: "nemotron_h_moe" },
  { id: "hidden", display_name: "HIDDEN MODEL", status: "available", path: "/models/unwanted.gguf" },
  { id: "m3", display_name: "Qwen 8B", status: "available",
    path: "/models/Huihui-gemma-4-26B-A4B-it-abliterated-Q4_K_M.gguf", config: "/work/strata-qwen8b.json", backend: "qwen4exp",
    params_total: 8e9, quantization: "Q4_K_M", context: 32768, ram_gb: 8.5, vram_gb: { least: 5.1, all: 9.0 } },
] };
let DL = { busy: false, job: null, disk_free_gb: 500.5, disk_total_gb: 1000.0, presets: {
  leanqwen: { repo: "headroomlabs/LeanQwen-35B-A3B-GGUF", file: "LeanQwen-35B-A3B-Q4_K_M.gguf", size:"36.1 GB", min_disk_gb:39, bytes:36107027744,
    note:"Экспериментально: русский язык и работа на MI50 не проверены", title:"LeanQwen 35B A3B", base:"Qwen4-35B-A3B", quant:"Q4_K_M", ctx:null, speed:null, ru:null, mtp:null, purpose:"coder-agent", exists:true, projector:{exists:false, bytes:902822144, experimental:true} },
  flint: { title: "Flint v1.1", file: "flint-v1.1-Q4_K_M.gguf", exists: true },
  medgemma2: { title: "MedGemma 2 26B-A4B", file: "medgemma-2-26B-A4B-it-Q6_K.gguf", exists: true, projector: {exists:false, bytes:1194828000}, download_only: false },
  "inkling-codingagent-q4": { repo: "Private-AI-US/Inkling-2-Mini-Abliterated-ShortThink-V2-CodingAgent-GGUF", title: "Inkling CodingAgent Q4", file: "Inkling-2-Mini-Abliterated-ShortThink-V2.1-CodingAgent-UD-Q4_K_XL.gguf", exists: true, download_only: false },
  nemotron: { title: "Nemotron 3.5 Lightning", file: "NVIDIA-Nemotron-3.5-Lightning-30B-A3B-Q4_0.gguf", exists: true, download_only: false },
  unused: { title: "Unused", file: "unused.gguf", exists: false },
  granite4: { repo: "unsloth/granite-4.0-h-small-GGUF", file: "granite-4.0-h-small-Q4_K_M.gguf", title: "Granite", note: "Экспериментально", exists: true, download_only: false },
  ornith: { repo: "o/r", file: "Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf", size: "23.7 GB", note: "4-6 bit + MTP", bytes: 23718411808, min_disk_gb: 25,
            exists: true, projector: {exists:false, bytes:899283200}, title: "Ornith-1.5 APEX-MTP-I Quality", quant: "4–6 bit", ctx: 131072,
            speed: "59–62", ru: "8.5–9/10", mtp: true, purpose: "universal",
            base: "Qwen3.6-35B-A3B" },
  gemma4: { repo: "k/r", file: "Huihui-gemma-4-26B-A4B-it-abliterated-Q4_K_M.gguf", size: "26.2 GB", note: "RL agent", bytes: 26200000000, min_disk_gb: 28,
         exists: true, projector: {exists:false, bytes:1194828320}, title: "KAT-Coder-V2.5-Dev APEX-MTP", quant: null, ctx: 131072,
         speed: null, ru: "9/10", mtp: true, purpose: "coder-agent",
         base: "Qwen3.6-35B-A3B" },
  pplx: { repo: "perplexity-ai/pplx-computer-qwen-3-8-27b-dflash2-gguf-20260826", file: "qwen38-27b-Q4_K_M.gguf",
         size: "16 GB", note: "движок пока не запускает arch qwen35", bytes: 16000000000, min_disk_gb: 20,
         exists: false, title: "PPLX 27B", quant: "Q4_K_M", ctx: null,
         speed: null, ru: null, mtp: null, purpose: "universal",
         base: "Qwen3.8-27B (PPLX27B)" },
} };
// Previously removed presets must not reappear when projector support is added.
for (const name of ["ornith-compact", "ornith-mini", "qwen36", "tiel", "minicpmv", "groot"]) {
  DL.presets[name] = { title: name, file: name + ".gguf", exists: true, projector: { exists: false } };
}
let cancelPost = 0;
let FAIL_DL = false;
global.fetch = async (u, opts) => {
  const url = String(u);
  if (url.indexOf("api/models/delete") >= 0) {
    const body = opts && JSON.parse(opts.body);
    posts.push({ url, body });
    return { ok: true, json: async () => ({ id: body && body.model, config_removed: true, file_removed: true }) };
  }
  if (url.indexOf("api/models/load") >= 0) { posts.push({ url, body: opts && JSON.parse(opts.body) }); return { ok: true, json: async () => ({ status: "loaded" }) }; }
  if (url.indexOf("api/models") >= 0) return { ok: true, json: async () => PAYLOAD };
  if (url.indexOf("api/downloads/cancel") >= 0) { cancelPost++; return { ok: true, json: async () => ({ cancelling: true }) }; }
  if (url.indexOf("api/downloads") >= 0 && opts && opts.method === "POST") {
    if (FAIL_DL) throw new Error("downloader down");
    const body = opts && JSON.parse(opts.body);
    posts.push({ url, body });
    const meta = body && body.preset && DL.presets[body.preset];
    DL.busy = true;
    DL.job = Object.assign({ state: "downloading", pct: 5, bytes_done: 5e9,
      bytes_total: meta ? meta.bytes : (body && body.bytes) || 100e9, speed_mibs: 42.5 }, body);
    return { ok: true, json: async () => ({ started: true, job: DL.job }) };
  }
  if (url.indexOf("api/downloads") >= 0) {
    if (FAIL_DL) throw new Error("downloader down");
    return { ok: true, json: async () => DL };
  }
  throw new Error("unexpected: " + url);
};
(async () => {
  let bad = 0;
  try { eval(src); } catch (e) { console.error("EVAL FAIL:", e); process.exit(1); }
  await new Promise(r => realSetTimeout(r, 40));
  const html = byId["models-list"].innerHTML;
  for (const [name, ok] of [
    ["RU: в памяти", html.includes("в памяти")],
    ["unwanted model hidden", !html.includes("HIDDEN MODEL")],
    ["RU: доступна + Загрузить", html.includes("доступна") && html.includes("Загрузить")],
    ["RU: недоступна + причина", html.includes("недоступна") && html.includes("нет движка для backend «gguf»")],
    ["params 35B · A3B", html.includes("35B") && html.includes("A3B")],
    ["ctx 32k", html.includes("ctx 32k")],
    ["VRAM: от ≈12 GiB", html.includes("от ≈12 GiB VRAM")],
    ["RAM: весов в RAM", html.includes("GiB весов в RAM")],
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
  // качалка: карточка видна, пресеты отрендерены с RU-нотками
  const cardOk = byId["dl-card"].hidden === false;
  console.log(cardOk ? "✓" : "✗", "dl-card видна при включённом downloader");
  if (!cardOk) bad++;
  const chips = byId["dl-presets"].innerHTML;
  const chipsOk = chips.includes('data-preset="ornith"') && chips.includes("23.7 GB")
    && chips.includes("128k") && chips.includes("59–62") && chips.includes("8.5–9/10")
    && chips.includes("универсал") && chips.includes("скачана")
    && !chips.includes('data-preset="unused"') && chips.includes('data-preset="granite4"')
    && chips.includes('data-preset="flint"')
    && chips.includes('data-preset="pplx"') && chips.includes('data-preset="leanqwen"')
    && !chips.includes('data-dl-load="granite4"') && !chips.includes('data-dl-load="ornith"') && chips.includes('data-dl-load="gemma4"')
    && chips.includes('data-preset="gemma4"') && chips.includes("26.2 GB")
    && chips.includes("9/10") && chips.includes("кодер-агент")
    && chips.includes('data-sort-col="size"') && chips.includes('data-sort-col="base"')
    && chips.includes("Ornith-1.5 APEX-MTP-I Quality") && chips.includes("Qwen3.6-35B-A3B")
    && chips.includes("Базовая модель")
    && !chips.includes("Kwaipilot");
  const leanRow = (chips.match(/<tr data-preset="leanqwen"[^>]*>[\s\S]*?<\/tr>/) || [""])[0];
  if (!leanRow.includes('data-dl-vision="leanqwen"') || !leanRow.includes('не проверено')) { console.log("✗ LeanQwen experimental vision warning missing"); bad++; }
  const medRow = (chips.match(/<tr data-preset="medgemma2"[^>]*>[\s\S]*?<\/tr>/) || [""])[0];
  if (!medRow.includes("MedGemma 2") || !medRow.includes('data-dl-vision="medgemma2"')) { console.log("✗ MedGemma preset/projector missing"); bad++; }
  const inkRow = (chips.match(/<tr data-preset="inkling-codingagent-q4"[^>]*>[\s\S]*?<\/tr>/) || [""])[0];
  if (!inkRow.includes("Inkling CodingAgent Q4") || !inkRow.includes('data-dl-load="inkling-codingagent-q4"') || !html.includes('Inkling CodingAgent Q4')) {
    console.log("✗ Inkling CodingAgent Q4 must be visible and loadable"); bad++;
  }
  if (!inkRow.includes('href="https://huggingface.co/Private-AI-US/Inkling-2-Mini-Abliterated-ShortThink-V2-CodingAgent-GGUF/resolve/main/Inkling-2-Mini-Abliterated-ShortThink-V2.1-CodingAgent-UD-Q4_K_XL.gguf"')) {
    console.log("✗ Inkling direct GGUF link is missing"); bad++;
  }
  const nemotronRow = (chips.match(/<tr data-preset="nemotron"[^>]*>[\s\S]*?<\/tr>/) || [""])[0];
  const nemotronOk = nemotronRow.includes("Nemotron 3.5 Lightning") && nemotronRow.includes('data-dl-load="nemotron"');
  console.log(nemotronOk ? "✓" : "✗", "Nemotron visible with experimental load button");
  if (!nemotronOk) bad++;
  console.log(chipsOk ? "✓" : "✗", "таблица пресетов: ячейки ctx/speed/ru/purpose + бейдж «скачана»");
  if (!chipsOk) bad++;
  const removedHidden = ["ornith-compact", "ornith-mini", "qwen36", "tiel", "minicpmv", "groot"]
    .every(name => !chips.includes('data-preset="' + name + '"') && !chips.includes('data-dl-vision="' + name + '"'));
  console.log(removedHidden ? "✓" : "✗", "previously removed presets stay hidden");
  if (!removedHidden) bad++;
  // выбор пресета: клик только выбирает (чип + описание), скачивание — кнопкой «Скачать»
  const hCard = byId["dl-card"]._h.click;
  if (chips.includes('data-dl-vision="ornith"') && chips.includes('data-dl-vision="gemma4"') && !chips.includes('data-dl-vision="granite4"')) console.log("✓ mmproj button only for supported model");
  else { console.log("✗ wrong mmproj buttons"); bad++; }
  if (hCard) {
    const dlPosts = () => posts.filter(x => x.url.indexOf("/api/downloads") >= 0 && x.url.indexOf("cancel") < 0).length;
    // сортировка по шапке: «Размер» asc → ▲, повторно → desc (gemma4 раньше ornith)
    await hCard({ target: { getAttribute: (a) => (a === "data-sort-col" ? "size" : null), closest: () => null } });
    const ascHtml = byId["dl-presets"].innerHTML;
    const ascOk = /<th class="sorted" data-sort-col="size">[^<]*▲/.test(ascHtml)
      && ascHtml.indexOf('data-preset="ornith"') < ascHtml.indexOf('data-preset="gemma4"');
    await hCard({ target: { getAttribute: (a) => (a === "data-sort-col" ? "size" : null), closest: () => null } });
    const descHtml = byId["dl-presets"].innerHTML;
    const descSOk = /<th class="sorted" data-sort-col="size">[^<]*▼/.test(descHtml)
      && descHtml.indexOf('data-preset="gemma4"') < descHtml.indexOf('data-preset="ornith"');
    console.log(ascOk && descSOk ? "✓" : "✗", "сортировка по «Размер»: asc ▲ / desc ▼, порядок строк");
    if (!(ascOk && descSOk)) bad++;
    // LeanQwen: explicit download choice, source links and untested-Russian warning.
    await hCard({ target: { getAttribute: a => a === "data-preset" ? "leanqwen" : null, closest: () => null } });
    const leanDesc = byId["dl-desc"].innerHTML;
    const leanOk = leanDesc.includes('href="https://huggingface.co/headroomlabs/LeanQwen-35B-A3B-GGUF"')
      && leanDesc.includes('/blob/main/LeanQwen-35B-A3B-Q4_K_M.gguf')
      && leanDesc.includes('rel="noopener noreferrer"') && leanDesc.includes('не проверены')
      && leanDesc.includes('≥ 39 GB');
    console.log(leanOk ? "✓" : "✗", "LeanQwen: ссылки и предупреждение о непроверенном русском");
    if (!leanOk) bad++;
    // скачанный пресет: старт → отказ dl.already без POST
    await hCard({ target: { getAttribute: (a) => (a === "data-preset" ? "ornith" : null), closest: () => null } });
    const beforeAl = dlPosts();
    const hStartAl = byId["dl-custom-start"]._h.click;
    if (hStartAl) {
      await hStartAl({});
      await new Promise(r => realSetTimeout(r, 15));
      const alOk = dlPosts() === beforeAl && byId["dl-msg"].textContent.includes("уже скачана");
      console.log(alOk ? "✓" : "✗", "уже скачана: старт отклонён, без POST + dl.already");
      if (!alOk) bad++;
    } else console.log("✗ нет обработчика кнопки dl-custom-start"), bad++;
    const before = dlPosts();
    await hCard({ target: { getAttribute: (a) => (a === "data-preset" ? "gemma4" : null), closest: () => null } });
    await new Promise(r => realSetTimeout(r, 10));
    const chipsHtml = byId["dl-presets"].innerHTML;
    const selOk = /data-preset="gemma4"[^>]*class="sel"/.test(chipsHtml);
    const dsc = byId["dl-desc"];
    const descOk = dsc.hidden === false && dsc.innerHTML.includes("k/r")
      && dsc.innerHTML.includes("RL-агент") && dsc.innerHTML.includes("Репозиторий")
      && dsc.innerHTML.includes("≥ 29 GB") && !dsc.innerHTML.includes("26.2 GB");
    const noPost = dlPosts() === before;
    console.log(selOk && descOk && noPost ? "✓" : "✗",
      "клик по пресету: выбор + описание, без POST"
      + (selOk ? "" : " [chip]") + (descOk ? "" : " [desc]") + (noPost ? "" : " [post]"));
    if (!(selOk && descOk && noPost)) bad++;
    // скачанный пресет из витрины не качается — выбор переключаем на нескачанный pplx
    // (его строка скрыта фильтром «только скачанные», но выбор кодом ещё доступен)
    await hCard({ target: { getAttribute: (a) => (a === "data-preset" ? "pplx" : null), closest: () => null } });
    await new Promise(r => realSetTimeout(r, 10));
    // старт — по кнопке «Скачать»
    const hStart2 = byId["dl-custom-start"]._h.click;
    if (hStart2) {
      await hStart2({});
      await new Promise(r => realSetTimeout(r, 30));
      const p = posts.find(x => x.url.indexOf("/api/downloads") >= 0 && x.url.indexOf("cancel") < 0);
      const okP = !!p && p.body && p.body.preset === "pplx";
      const cleared = !byId["dl-presets"].innerHTML.includes('class="sel"') && dsc.hidden === true;
      console.log(okP && cleared ? "✓" : "✗", "кнопка Скачать → POST {preset:pplx}, выбор сброшен"
        + (okP ? "" : " [post]") + (cleared ? "" : " [sel]"));
      if (!(okP && cleared)) bad++;
    } else console.log("✗ нет обработчика кнопки Скачать"), bad++;
    // кнопка «Загрузить» — только у скачанной строки; клик → POST /api/models/load
    const chipsLd = byId["dl-presets"].innerHTML;
    const btnOk = !chipsLd.includes('data-dl-load="ornith"') && chipsLd.includes('data-dl-load="gemma4"')
      && !chipsLd.includes('data-dl-load="pplx"');
    console.log(btnOk ? "✓" : "✗", "кнопка Загрузить скрыта у активной Ornith");
    if (!btnOk) bad++;
    await hCard({ target: { getAttribute: (a) => (a === "data-dl-load" ? "gemma4" : null), closest: () => null } });
    await new Promise(r => realSetTimeout(r, 15));
    const ldPosts = posts.filter(x => x.url.indexOf("api/models/load") >= 0);
    const pLd = ldPosts[ldPosts.length - 1];
    const ldOk = !!pLd && pLd.body && pLd.body.model === "m3";   // registry ID, not a guessed slug
    const swOk = byId["dl-msg"].textContent.includes("Переключаю");
    console.log(ldOk && swOk ? "✓" : "✗", "клик Загрузить → POST /api/models/load {model:m3} + «Переключаю»"
      + (ldOk ? "" : " [post]") + (swOk ? "" : " [msg]"));
    if (!(ldOk && swOk)) bad++;
  } else console.log("✗ нет click-обработчика dl-card"), bad++;
  // Status changes must update both the status chip and load buttons without a download change.
  PAYLOAD.models[0].status = "available"; PAYLOAD.models[0].current = false;
  const activeGemma = PAYLOAD.models.find(x => x.id === "m3");
  activeGemma.status = "loaded"; activeGemma.current = true;
  await byId["models-refresh"]._h.click();
  await new Promise(r => realSetTimeout(r, 20));
  const switched = byId["dl-presets"].innerHTML;
  const switchOK = switched.includes('data-dl-load="ornith"') && !switched.includes('data-dl-load="gemma4"');
  console.log(switchOK ? "✓" : "✗", "статус и кнопки обновляются после переключения модели");
  if (!switchOK) bad++;
  PAYLOAD.models[0].status = "loaded"; PAYLOAD.models[0].current = true;
  activeGemma.status = "available"; activeGemma.current = false;
  await byId["models-refresh"]._h.click();
  await new Promise(r => realSetTimeout(r, 20));
  // прогресс: имя + проценты
  const progOk = byId["dl-progress"].hidden === false && byId["dl-status"].textContent.includes("5%")
    && byId["dl-name"].textContent.includes("pplx");
  console.log(progOk ? "✓" : "✗", "прогресс-бар: имя + %");
  if (!progOk) bad++;
  // прогресс: скачано/осталось/скорость
  const stTxt = byId["dl-status"].textContent;
  const szOk = stTxt.includes("5.0 GB / 16.0 GB") && stTxt.includes("осталось 11.0 GB")
    && stTxt.includes("42.5 MiB/s");
  console.log(szOk ? "✓" : "✗", "прогресс: размеры скачано/осталось + скорость (" + stTxt + ")");
  if (!szOk) bad++;
  // строка свободного места на диске (первый dlPoll)
  const diskOk = byId["dl-disk"].hidden === false && byId["dl-disk"].textContent.includes("500.5")
    && byId["dl-disk"].textContent.includes("1000");
  console.log(diskOk ? "✓" : "✗", "свободно на диске: 500.5/1000.0 GB показаны");
  if (!diskOk) bad++;
  // отмена
  const hCancel = byId["dl-cancel"]._h.click;
  if (hCancel) {
    await hCancel({});
    const okC = cancelPost === 1;
    console.log(okC ? "✓" : "✗", "кнопка Отменить → POST /api/downloads/cancel");
    if (!okC) bad++;
  } else console.log("✗ нет click-обработчика dl-cancel"), bad++;
  // валидация кастома: пустой repo → needrepo
  const hStart = byId["dl-custom-start"]._h.click;
  if (hStart) {
    await hStart({});
    const okN = byId["dl-msg"].textContent.includes("org/repo");
    console.log(okN ? "✓" : "✗", "кастом без repo → dl.needrepo");
    if (!okN) bad++;
  } else console.log("✗ нет click-обработчика dl-custom-start"), bad++;
  // относительные URL (тот же :8085, без :8091)
  const relOk = posts.every(x => !x.url.includes("8091") && !x.url.includes("127.0.0.1"))
    && posts.some(x => x.url.indexOf("/api/downloads") === 0);
  console.log(relOk ? "✓" : "✗", "URL качалки относительные (/api/downloads, без порта)");
  if (!relOk) bad++;
  // табличка описания: авто-текущая модель (m1), клик по m3 переключает, повторный — закрывает
  const t1 = byId["models-list"].innerHTML;
  const autoOk = t1.includes("m-desc") && t1.includes("/models/Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf") && t1.includes("Описание модели");
  console.log(autoOk ? "✓" : "✗", "описание: раскрыта карточка текущей модели (m1)");
  if (!autoOk) bad++;
  const hList = byId["models-list"]._h.click;
  if (hList) {
    await hList({ target: { getAttribute: (a) => (a === "data-id" ? "m3" : null) } });
    const t2 = byId["models-list"].innerHTML;
    const selOk = t2.includes("/models/Huihui-gemma-4-26B-A4B-it-abliterated-Q4_K_M.gguf") && t2.includes("Q4_K_M") && !t2.includes("/models/Ornith-1.5-35B-A3B-APEX-MTP-I-Quality.gguf");
    console.log(selOk ? "✓" : "✗", "клик по карточке → табличка описания m3");
    if (!selOk) bad++;
    await hList({ target: { getAttribute: (a) => (a === "data-id" ? "m3" : null) } });
    const closed = !byId["models-list"].innerHTML.includes("m-desc");
    console.log(closed ? "✓" : "✗", "повторный клик — табличка закрыта");
    if (!closed) bad++;
    await hList({ target: { getAttribute: (a) => (a === "data-id" ? "m3" : null) } });
  } else console.log("✗ нет click-обработчика моделей"), bad++;
  // удаление модели: confirm → POST api/models/delete → заметка об успехе
  if (hList) {
    const before = confirms;
    await hList({ target: { getAttribute: (a) => (a === "data-delete" ? "m2" : null) } });
    await new Promise(r => realSetTimeout(r, 20));
    const dp = posts.find(x => x.url.indexOf("api/models/delete") >= 0);
    const delOk = confirms === before + 1 && !!dp && dp.body && dp.body.model === "m2"
      && byId["models-note"].textContent.includes("удалена");
    console.log(delOk ? "✓" : "✗", "Удалить: confirm → POST delete {model:m2} → «удалена»");
    if (!delOk) bad++;
  }
  // A transient poll failure does not claim the download service stopped;
  // repeated failures remain visible, and the fixed timer recovers automatically.
  const timer = intervals.find(x => x.ms === 2000);
  if (timer) {
    FAIL_DL = true;
    timer.fn(); await new Promise(r => realSetTimeout(r, 20));
    const transient = !byId["dl-msg"].textContent.includes("Не удалось получить статус");
    timer.fn(); await new Promise(r => realSetTimeout(r, 20));
    timer.fn(); await new Promise(r => realSetTimeout(r, 20));
    const repeated = byId["dl-card"].hidden === false
      && byId["dl-msg"].textContent.includes("Загрузка может продолжаться")
      && !byId["dl-msg"].textContent.includes("restart");
    FAIL_DL = false;
    DL.job.bytes_done = 6e9;
    DL.job.pct = 6;
    timer.fn(); await new Promise(r => realSetTimeout(r, 20));
    const recovered = !byId["dl-msg"].textContent && byId["dl-status"].textContent.includes("6%");
    console.log(transient && repeated && recovered ? "✓" : "✗", "poll: временный сбой, предупреждение и восстановление");
    if (!(transient && repeated && recovered)) bad++;

    // An exception in UI rendering is not reported as a network failure.
    const statusEl = byId["dl-status"];
    const oldText = statusEl.textContent;
    Object.defineProperty(statusEl, "textContent", {configurable: true, set() { throw new Error("test render"); }});
    const savedError = console.error;
    console.error = () => {};
    timer.fn(); await new Promise(r => realSetTimeout(r, 20));
    console.error = savedError;
    const displayError = byId["dl-msg"].textContent.includes("не удалось его отобразить")
      && !byId["dl-msg"].textContent.includes("недоступен");
    Object.defineProperty(statusEl, "textContent", {configurable: true, writable: true, value: oldText});
    timer.fn(); await new Promise(r => realSetTimeout(r, 20));
    console.log(displayError && !byId["dl-msg"].textContent ? "✓" : "✗", "ошибка отрисовки и последующее восстановление");
    if (!displayError || byId["dl-msg"].textContent) bad++;
  } else console.log("✗ нет таймера повторного опроса"), bad++;
  // A row-level download starts the chosen preset directly, without a prior selection.
  DL.busy = false; DL.job = null;
  DL.presets = Object.assign({}, DL.presets, {"inkling-codingagent-q4": Object.assign({}, DL.presets["inkling-codingagent-q4"], {exists: false})});
  if (timer) { timer.fn(); await new Promise(r => realSetTimeout(r, 30)); }
  const inkDownload = (byId["dl-presets"].innerHTML.match(/<tr data-preset="inkling-codingagent-q4"[^>]*>[\s\S]*?<\/tr>/) || [""])[0];
  const rowButton = inkDownload.includes('data-dl-start="inkling-codingagent-q4"');
  const click = byId["dl-card"]._h.click;
  if (click) {
    await click({target: {getAttribute: a => a === "data-dl-start" ? "inkling-codingagent-q4" : null, closest: () => null}});
    await new Promise(r => realSetTimeout(r, 30));
  }
  const lastPost = posts.filter(x => x.url === "/api/downloads").pop();
  const directStarted = rowButton && lastPost && lastPost.body.preset === "inkling-codingagent-q4";
  console.log(directStarted ? "✓" : "✗", "Inkling row: visible direct link and one-click download starts correct preset");
  if (!directStarted) bad++;
  console.log(bad === 0 ? "SMOKE OK" : "SMOKE FAIL (" + bad + ")");
  process.exit(bad ? 1 : 0);
})().catch(e => { console.error("ASYNC FAIL:", e); process.exit(1); });
