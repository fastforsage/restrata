/* restrata: редизайн вкладки «Монитор» родного веба PolyStrata (:8085).
 *
 * Данные из двух same-origin источников, никаких новых портов/прокси:
 *   1) GET /metrics  — нативная телеметрия сервера (live/engine/hardware/requests);
 *   2) /web/panel-data.js — window.PANEL_DATA от metrics-writer.py внутри контейнера
 *      (турбина, вентиляторы платы, диски per-device, RAM, swap, раскладка экспертов).
 *
 * Родную разметку вкладки НЕ удаляем (app.js продолжает писать в свои узлы —
 * пилюля, «Выгрузить» и пр. живут), только скрываем CSS-правилом и рисуем свой макет.
 * Тема: следует за html[data-theme] родного переключателя + prefers-color-scheme.
 */
(function () {
  "use strict";

  var POLL_MS = 2000, HIST = 40;
  var M = null;   // последний /metrics
  var D = null;   // последний PANEL_DATA
  var miss = 0;
  var S = {};     // локальные спарклайны: key -> ring buffer
  var MK = {};    // значения из /metrics для подсветки/компакта (заполняет renderMetrics)
  var COMPACT = true;
  try { COMPACT = (typeof localStorage === "undefined") || localStorage.getItem("strata.compact") !== "0"; } catch (e) {}

  function el(id) { return document.getElementById(id); }
  function j(v) { return (v === undefined || v === null) ? "—" : v; }
  function fmt(n, d) {
    if (n === undefined || n === null || isNaN(n)) return "—";
    return Number(n).toLocaleString(langOf() === "ru" ? "ru-RU" : "en-US", { minimumFractionDigits: d || 0, maximumFractionDigits: d || 0 });
  }
  function pct(a, b) { return (a && b) ? Math.max(0, Math.min(100, 100 * a / b)) : 0; }

  /* --- локализация: следует выбору языка родного веба (Настройки → Language).
     Полные словари ru+en; остальные языки родного веба показывают английский
     (последовательный fallback вместо смеси двух языков). en — ключ и дефолт. --- */
  function langOf() {
    try { if (window.StrataI18n && window.StrataI18n.lang) return window.StrataI18n.lang; } catch (e) {}
    try { return JSON.parse(localStorage.getItem("strata.lang") || '"en"') || "en"; } catch (e) { return "en"; }
  }
  var RU = {
    // вкладки-секции и карточки
    "Engine": "Движок", "GPU": "GPU", "Host": "Хост", "Diagnostics": "Диагностика", "Requests": "Запросы",
    "Model state": "Состояние модели", "Speed": "Скорость", "VRAM": "VRAM", "GPU temp": "Температура GPU",
    "Power": "Питание", "CPU": "CPU", "Disk (read)": "Диск (чтение)", "GPU fan": "Турбина GPU",
    "Experts": "Эксперты", "Host RAM": "RAM хоста", "Engine swap": "Своп движка", "Context": "Контекст",
    "Disks · per-device (IOPS / MiB·s⁻¹ / %util, 2 s window)": "Диски · per-device (IOPS / МиБ·с⁻¹ / %util, окно 2 с)",
    "Board fans (hwmon)": "Вентиляторы платы (hwmon)", "System alerts": "Алерты системы",
    "Recent requests": "Недавние запросы",
    // состояния и статусы
    "Idle": "Ожидание", "Unloaded": "Выгружена", "Reading prompt": "Читаю промпт", "Generating": "Генерация",
    "Queued": "В очереди", "Error": "Ошибка", "Loading": "Загрузка",
    "No requests yet": "Запросов пока нет",
    "Waiting for a request": "Жду запроса",
    "Reading prompt… {0} / {1} tok.": "Читаю промпт… {0} / {1} ток.",
    "Generating… {0} / {1} tok. · {2} s": "Генерация… {0} / {1} ток. · {2} с",
    // подсказки/подписи
    "Decode": "Декод", "Prefill": "Префилл",
    "limit {0} W": "лимит {0} Вт", "read · target ≈0 while generating": "read · цель при генерации ≈0",
    "tacho 0 (no response)": "тахо 0 (не отвечает)", "auto": "авто", "curve": "кривая",
    "curve target {0}%": "цель кривой {0}%",
    "no fan table in VBIOS (common on MI50) — see INSTALL §13.2": "нет fan-таблицы в VBIOS (частый случай MI50) — см. INSTALL §13.2",
    "{0} threads": "{0} потоков",
    "in RAM (mlock) · on disk {0}": "в RAM (mlock) · на диске {0}",
    "no data — is the writer running?": "данных нет — writer не запущен?",
    "{0} GiB free": "{0} GiB своб.", "of {0} GiB · load {1}": "из {0} GiB · load {1}",
    "VmSwap · mlock {0} GiB": "VmSwap · mlock {0} GiB",
    "Reading weights while generating must be ≈0. Sustained >80% util — bottleneck (OCCT Disk Test method).":
      "Чтение весов при генерации должно быть ≈0. Устойчиво &gt;80% util — узкое место (методика OCCT Disk Test).",

    "chips not found — on the host: sensors-detect + modprobe nct6775/it87 (INSTALL §13.3)": "чипы не найдены — на хосте: sensors-detect + modprobe nct6775/it87 (INSTALL §13.3)",
    "Thresholds: GPU ≥80° warn, ≥84° crit; engine swap >0.1 GiB; weight reads while generating.":
      "Пороги: GPU ≥80° warn, ≥84° crit; своп движка &gt;0,1 GiB; чтение весов при генерации.",
    "Full prompt/answer texts and every timing — in the «Запросы» tab (built-in API monitor).":
      "Полные тексты промптов/ответов и все тайминги — во вкладке «Запросы» (встроенный API-монитор).",
    "restrata sensors: web/panel-data.js (metrics-writer in the container, every 2 s) · native metrics: GET /metrics · fan curve: ./manage.sh fan-gpu (INSTALL §13.2).":
      "Датчики restrata: web/panel-data.js (metrics-writer в контейнере, каждые 2 с) · нативные метрики: GET /metrics · кривая турбины: ./manage.sh fan-gpu (INSTALL §13.2).",
    "Compact: on": "Компактно: вкл",
    "no data: /web/panel-data.js is empty — is the writer running?": "данных нет: /web/panel-data.js пуст — writer не запущен?",
    "no data: /web/panel-data.js is not served": "данных нет: /web/panel-data.js не отдается сервером",
    // менеджер моделей
    "Models": "Модели", "Load": "Загрузить", "Unload": "Выгрузить", "working…": "работаю…",
    "Available": "Доступна", "Unavailable": "Недоступна", "Loaded": "В памяти",
    "ctx {0}": "ctx {0}", "multimodal": "мультимодальная", "no models found": "модели не найдены",
    "model {0}: {1} failed — {2}": "модель {0}: {1} не удалось — {2}",
    "engine busy — wait for the current request to finish": "движок занят — дождитесь завершения текущего запроса",
    // алерты
    "Engine is swapping ({0} GiB) — decode will stall: free RAM or lower STRATA_CONV_CACHE_MIB.":
      "Движок свопится ({0} GiB) — decode просядет: освободите RAM или уменьшите STRATA_CONV_CACHE_MIB.",
    "Heavy disk reads ({0} {1} MiB/s) with the model loaded — check --lock-experts.":
      "Активное чтение диска ({0} {1} МиБ/с) при загруженной модели — проверьте --lock-experts.",
    "GPU {0}°C (junction) — stop the load; after it cools: ./manage.sh fan-gpu 80 (§13.2).":
      "GPU {0}°C (junction) — остановите нагрузку; после остывания: ./manage.sh fan-gpu 80 (§13.2).",
    "GPU hot: {0}°C (junction) — raise the fan speed (§13.2).": "GPU горячо: {0}°C (junction) — поднимите обороты турбины (§13.2).",
    "Fan stalled (0 RPM) at {0}°C — check the fan connector (§13.2).": "Турбина стоит (0 RPM) при {0}°C — проверьте разъём вентилятора (§13.2).",
    "All nominal — temperatures and fans within range, disks quiet.": "Всё в норме — температуры и обороты в пределах, диски спокойны.",
    // hero-блок «где живут эксперты»/Throughput (в духе майа-дашборда)
    "decode · last request": "decode · последний запрос",
    "Time per token": "Время на токен",
    "Ready": "Готова",
    "last answer: {0} tok • {1} s": "последний ответ: {0} ток • {1} с",
    // таблицы
    "Time": "Время", "Status": "Статус", "Prompt": "Промпт", "Decode t/s": "Декод, т/с",
    "Hit VRAM": "Hit VRAM", "Dur.": "Длит.", "Device": "Устройство", "Read": "Чтение", "Write": "Запись",
    "Done": "Готово", "Max tokens": "Лимит ток.", "Stopped": "Остановлен", "Closed": "Соединение закрыто", "Timeout": "Таймаут", "s": "с",
    "GPU load": "Загрузка GPU",
    "GiB free": "GiB своб.", "MiB/s": "МиБ/с",
    "idle — quiet while generating": "простой — при генерации так и должно быть",
    "manual": "ручной", "Reused": "Из кэша", "Output": "Ответ",
    "live metrics unavailable: {0}": "live-метрики недоступны: {0}",
    "metrics render error: {0}": "ошибка рендера live-метрик: {0}",
    "Compact: off": "Компактно: выкл",
    "server did not respond within 8 s (under load?)": "сервер не ответил за 8 с (нагрузка?)",
    "server uses a non-default API key (1234): save yours in the Settings tab — the panel picks it up without reload":
      "сервер запущен с API-ключом, отличным от дефолта (1234): сохраните свой во вкладке «Настройки», панель подхватит без перезагрузки",
    "sysfs current_link": "sysfs current_link", "sysfs link unavailable": "sysfs link недоступен",
    "hidden while idle: {0}": "скрыто в простое: {0}",
    "IOPS (R/W)": "IOPS (Ч/З)", "%util": "%util", "Chip": "Чип", "Ch": "Канал", "Mode": "Режим"
  };
  function t(en) {
    var s = langOf() === "ru" ? (RU[en] || en) : en;
    for (var i = 1; i < arguments.length; i++) s = s.replace("{" + (i - 1) + "}", String(arguments[i]));
    return s;
  }
  var STATE_EN = { idle: "Idle", reading: "Reading prompt", generating: "Generating",
                   unloaded: "Unloaded", queued: "Queued", error: "Error", loading: "Loading" };
  function stateName(s) { return t(STATE_EN[s] || s); }


  var CSS = [
    ".rp{font:13px/1.45 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}",
    ".rp .rp-grid{display:grid;grid-template-columns:repeat(6,1fr);gap:14px}",
    ".rp .rp-card{border:1px solid var(--line,rgba(128,128,128,.25));border-radius:16px;padding:16px 18px;background:var(--card,rgba(128,128,128,.06));display:flex;flex-direction:column;min-height:128px}",
    ".rp .rp-card h3{font-size:12px;color:var(--muted,rgba(128,128,128,.8));margin:0 0 10px;font-weight:500;letter-spacing:.01em;display:flex;align-items:center;gap:7px}",
    ".rp h3 svg{width:14px;height:14px;stroke:currentColor;fill:none;stroke-width:1.6;opacity:.75;flex:none;overflow:visible}",
    ".rp .rp-big{font-size:30px;font-weight:700;letter-spacing:-.02em;line-height:1.05}",
    ".rp .rp-big.mid{font-size:21px}",
    ".rp .rp-big small{font-size:14px;font-weight:500;color:var(--muted,rgba(128,128,128,.8));margin-left:5px}",
    ".rp .rp-sub{font-size:12px;color:var(--muted,rgba(128,128,128,.8));margin-top:7px}",
    ".rp .rp-spark{margin-top:auto;padding-top:12px}",
    ".rp .rp-spark svg{width:100%;height:36px;display:block}",
    ".rp .rp-lvl{margin-top:12px;height:30px;border-radius:8px;background:var(--rp-pale,#10b9811a);position:relative;overflow:hidden}",
    ".rp .rp-lvl i{position:absolute;left:0;top:0;bottom:0;background:var(--rp-accent,#10b981);opacity:.8;border-radius:8px;transition:width .5s}",
    ".rp .rp-lvl.amber{background:#f59e0b1a}.rp .rp-lvl.amber i{background:#f59e0b}",
    ".rp .rp-lvl.blue{background:#3b82f61a}.rp .rp-lvl.blue i{background:#3b82f6}",
    ".rp .rp-fanrow{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}",
    ".rp .rp-fanrow .rpm{font-size:13px;color:var(--muted,rgba(128,128,128,.8));border-bottom:1px dotted currentColor}",
    ".rp .rp-curve{margin-top:10px}.rp .rp-curve svg{width:100%;height:58px;display:block}",
    ".rp .rp-curve .ax{display:flex;justify-content:space-between;font-size:10px;color:var(--muted,rgba(128,128,128,.8))}",
    ".rp .rp-triple{display:flex;gap:8px;margin-top:8px}",
    ".rp .rp-triple .t{flex:1;background:rgba(128,128,128,.08);border-radius:8px;padding:5px 8px;text-align:center}",
    ".rp .rp-triple .v{font-size:15px;font-weight:700}",
    ".rp .rp-triple .k{font-size:9.5px;color:var(--muted,rgba(128,128,128,.8));text-transform:uppercase;letter-spacing:.05em}",
    ".rp .rp-scale{display:flex;justify-content:space-between;font-size:9px;color:var(--muted,rgba(128,128,128,.8));margin-top:2px}",
    ".rp .rp-cores{display:grid;grid-template-columns:repeat(8,1fr);gap:4px;margin-top:8px}",
    ".rp .rp-cores .c{display:flex;flex-direction:column;align-items:center;gap:2px}",
    ".rp .rp-cores .c .b{width:100%;height:28px;border-radius:4px;background:rgba(16,177,129,.12);position:relative;overflow:hidden}",
    ".rp .rp-cores .c.hot .b{background:rgba(245,158,11,.12)}",
    ".rp .rp-cores .c .b i{position:absolute;left:0;right:0;bottom:0;background:#10b981;border-radius:4px;transition:height .4s}",
    ".rp .rp-cores .c.hot .b i{background:#f59e0b}",
    ".rp .rp-cores .c .n{font-size:9px;color:var(--muted,rgba(128,128,128,.8));font-variant-numeric:tabular-nums}",
    ".rp .w3{grid-column:span 3}.rp .w2{grid-column:span 2}.rp .w4{grid-column:span 4}.rp .w6{grid-column:span 6}",
    ".rp .rp-sect{grid-column:1/-1;display:flex;align-items:center;gap:10px;margin:10px 0 -2px;font-size:10.5px;font-weight:600;letter-spacing:.12em;text-transform:uppercase;color:var(--muted,rgba(128,128,128,.8))}",
    ".rp .rp-sect i{flex:1;height:1px;background:var(--line,rgba(128,128,128,.22))}",
    ".rp .rp-card.warn{border-color:#f59e0b}",
    ".rp .rp-card.crit{border-color:#ef4444}",
    ".rp .rp-card.warn>h3{color:#d29922}",
    ".rp .rp-card.crit>h3{color:#e5534b}",
    ".rp.compact .rp-card.idle{display:none}",
    "@media (max-width:1200px){.rp .rp-grid{grid-template-columns:repeat(2,1fr)}.rp .w6,.rp .w4,.rp .w3{grid-column:span 2}}",
    "@media (max-width:720px){.rp .rp-grid{grid-template-columns:1fr}.rp .w6,.rp .w4,.rp .w3,.rp .w2{grid-column:span 1}}",
    ".rp table{width:100%;border-collapse:collapse;font-size:13px}",
    ".rp th{text-align:left;font-size:10.5px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--muted,rgba(128,128,128,.8));padding:4px 8px 8px}",
    ".rp td{padding:7px 8px;border-top:1px solid var(--line,rgba(128,128,128,.18))}",
    ".rp th.num,.rp td.num{text-align:right;font-variant-numeric:tabular-nums}",
    ".rp tr.hot td{color:#d29922}",
    ".rp .rp-mode{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;border:1px solid var(--line,rgba(128,128,128,.25));color:var(--muted,rgba(128,128,128,.8))}",
    ".rp .rp-mode.manual{color:#3b82f6;border-color:#3b82f6}",
    ".rp .rp-alert{display:flex;gap:10px;padding:10px 14px;border-radius:12px;font-size:13px;margin-bottom:8px}",
    ".rp .rp-alert.warn{background:#f59e0b1a;color:#d29922}",
    ".rp .rp-alert.bad{background:#e5534b1a;color:#e5534b}",
    ".rp .rp-alert.ok{background:#10b9811a;color:#10b981}",
    ".rp .rp-donut{display:flex;gap:22px;align-items:center}",
    ".rp .rp-donut svg{width:118px;height:118px}",
    ".rp .rp-donut .lg{flex:1;font-size:12.5px}",
    ".rp .rp-donut .lg .l{display:flex;justify-content:space-between;padding:3px 0;color:var(--muted,rgba(128,128,128,.8))}",
    ".rp .rp-donut .lg .l b{color:inherit;font-weight:600}",
    ".rp .rp-donut .sw{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:7px}",
    ".rp .rp-state{display:flex;align-items:center;gap:14px;flex-wrap:wrap}",
    ".rp .rp-badge{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted,rgba(128,128,128,.8))}",
    ".rp .rp-badge .d{width:7px;height:7px;border-radius:50%;background:currentColor;opacity:.4}",
    ".rp .rp-badge.on{color:inherit;font-weight:600}.rp .rp-badge.on.reading .d{background:#14b8a6;opacity:1}",
    ".rp .rp-badge.on.generating .d{background:#10b981;opacity:1}.rp .rp-badge.on.error .d{background:#e5534b;opacity:1}",
    ".rp .rp-track{height:6px;border-radius:3px;background:rgba(128,128,128,.2);margin-top:10px;overflow:hidden}",
    ".rp .rp-track i{display:block;height:100%;width:0;background:#10b981;border-radius:3px;transition:width .4s}",
    /* hero Throughput (майа-стиль): гигантский decode последнего запроса */
    ".rp .rp-hero{display:flex;gap:16px;align-items:center;flex-wrap:wrap;width:100%}",
    ".rp .rp-hero-num{font-size:56px;font-weight:800;letter-spacing:-.03em;line-height:1;font-variant-numeric:tabular-nums;"
    + "background:linear-gradient(135deg,#22d3ee 0%,#818cf8 55%,#a855f7 100%);-webkit-background-clip:text;background-clip:text;color:transparent}",
    ".rp .rp-hero-side{display:flex;flex-direction:column;gap:2px;min-width:120px}",
    ".rp .rp-hero-unit{font-size:14px;font-weight:600}",
    ".rp .rp-hero-pf{font-size:12.5px;color:var(--muted,rgba(128,128,128,.8));margin-top:4px}",
    ".rp .rp-hero-pf b{font-weight:700;color:inherit}",
    ".rp .rp-hero-st{display:flex;align-items:center;gap:0;flex-wrap:wrap;font-size:12.5px;color:var(--muted,rgba(128,128,128,.8));margin-top:12px;width:100%}",
    ".rp .rp-dot{width:8px;height:8px;border-radius:50%;background:#10b981;display:inline-block;margin-right:7px;flex:none}",
    ".rp .rp-dot.off{background:#9ca3af}",
    ".rp .rp-hstats{display:flex;gap:22px;flex-wrap:wrap;margin-top:12px;padding-top:11px;width:100%;"
    + "border-top:1px solid rgba(128,128,128,.18)}",
    ".rp .rp-hstats>div{display:flex;flex-direction:column;gap:3px}",
    ".rp .rp-hstats span{font-size:10.5px;color:var(--muted,rgba(128,128,128,.8));text-transform:uppercase;letter-spacing:.06em}",
    ".rp .rp-hstats b{font-size:17px;font-weight:700;font-variant-numeric:tabular-nums}",
    /* сегмент-бар «где живут эксперты» (VRAM / RAM / SSD) с легендой GiB */
    ".rp .rp-stack{display:flex;height:24px;border-radius:7px;overflow:hidden;background:rgba(128,128,128,.14);margin-top:13px}",
    ".rp .rp-stack i{display:block;height:100%;min-width:1px}",
    ".rp .rp-stack .s-vram{background:linear-gradient(90deg,#22d3ee,#6366f1 55%,#a855f7)}",
    ".rp .rp-stack .s-ram{background:#f59e0b}",
    ".rp .rp-stack .s-ssd{background:#64748b}",
    ".rp .rp-stack-lg{display:flex;gap:16px;flex-wrap:wrap;font-size:11.5px;margin-top:9px}",
    ".rp .rp-stack-lg .k{display:inline-flex;align-items:center;gap:6px;color:var(--muted,rgba(128,128,128,.8))}",
    ".rp .rp-stack-lg b{font-weight:600;color:inherit}",
    ".rp .rp-stack-lg .sw{width:9px;height:9px;border-radius:2px;display:inline-block;flex:none}",
    /* спарклайны — maya-градиент вместо плоской заливки */
    ".rp .rp-lvl i{background:linear-gradient(90deg,#10b981,#22d3ee)}",
    "#view-monitor>*:not(#restrata-panel){display:none!important}",
    "@media(max-width:1100px){.rp .rp-grid{grid-template-columns:repeat(2,1fr)}.rp .w2,.rp .w3,.rp .w4,.rp .w6{grid-column:span 2}}",
  ].join("\n");

  var ICON = {
    fan: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="2.4"/><path d="M12 9.6c0-3-1-5.6 1.6-7 2.4 1 2.6 4.4.4 6.4M14.3 13c2.7 1.5 5.4 1.6 6 .4-.8-2.5-4-3.2-6.6-1.6M10 14.4c-2.6 1.6-3.7 4-2.6 5.6 2.5.4 4.6-2.4 4.6-5.4M10.4 11c-2.9-.3-5.3.8-5.7 2.6 1.9 1.8 5 1 6.6-1.6"/></svg>',
    exp: '<svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="3"/><path d="M3 9h18M9 3v18"/></svg>',
    ram: '<svg viewBox="0 0 24 24"><rect x="2" y="7" width="20" height="10" rx="2"/><path d="M6 12h4M22 10v4"/></svg>',
    disk: '<svg viewBox="0 0 24 24"><ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/></svg>',
    al: '<svg viewBox="0 0 24 24"><path d="M12 3l10 18H2L12 3zM12 10v5M12 18v.5"/></svg>',
    ctx: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 3v9l6 4"/></svg>',
    req: '<svg viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h10"/></svg>',
    model: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="8"/><path d="M9.5 9.5c-1.4 0-2.5 1.1-2.5 2.5s1.1 2.5 2.5 2.5 2.5-1.1 2.5-2.5M14.5 9.5c1.4 0 2.5 1.1 2.5 2.5s-1.1 2.5-2.5 2.5-2.5-1.1-2.5-2.5"/></svg>',
  };
  ICON.fans = ICON.fan;

  function sparkHTML(arr, color, range) {
    if (!arr || arr.length < 2) return "";
    /* range фиксирует шкалу (например [0,100] для °C): иначе min-max автоскейл
       превращает шум ±1° целочисленного датчика в «полноростовую» волну */
    var mx = range ? range[1] : Math.max.apply(null, arr), mn = range ? range[0] : Math.min.apply(null, arr);
    var W = 100, H = 36, pad = 2, pts = [];
    for (var i = 0; i < arr.length; i++) {
      var x = i * W / (arr.length - 1);
      var y = H - pad - (Math.min(mx, Math.max(mn, arr[i])) - mn) / (mx - mn || 1) * (H - 2 * pad);
      pts.push(x.toFixed(1) + "," + y.toFixed(1));
    }
    var line = pts.join(" ");
    return '<svg viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none">'
      + '<polygon points="' + line + " " + W + "," + H + " 0," + H + '" fill="' + color + '" opacity=".12"/>'
      + '<polyline points="' + line + '" fill="none" stroke="' + color + '" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  }

  function pushS(key, v) {
    (S[key] = S[key] || []).push(v);
    if (S[key].length > HIST) S[key].shift();
    return S[key];
  }
  function colorOf(name) {
    var map = { green: "#10b981", teal: "#14b8a6", amber: "#f59e0b", blue: "#3b82f6" };
    return map[name] || "#10b981";
  }

  function sect(t) {
    return '<div class="rp-sect"><span>' + t + "</span><i></i></div>";
  }
  function cardW(id, cls, inner) {
    return '<div class="rp-card' + (cls ? " " + cls : "") + '" id="rp-card-' + id + '">' + inner + "</div>";
  }
  function markc(n, cls, on) {
    var w = el("rp-card-" + n);
    if (w && w.classList) w.classList.toggle(cls, !!on);
  }
  function applyCompact() {
    var r = el("restrata-panel");
    if (r && r.classList) r.classList.toggle("compact", COMPACT);
    var b = el("rp-compact");
    if (b) b.textContent = t(COMPACT ? "Compact: on" : "Compact: off");
  }

  /* целые диски без партиций (nvme0n1p2, sda1 — мимо) */
  function wholeDisks(list) {
    return (list || []).filter(function (x) { return !/\d$/.test(x.dev) || /^nvme\d+n\d+$/.test(x.dev); });
  }

  /* кривая оборотов: "40:30,55:45,..." -> SVG с точкой "сейчас" (как в LACT) */
  function fanCurveSVG(str, tempC, pctFan) {
    var pts = String(str || "").split(",").map(function (s) {
      var a = s.split(":").map(Number);
      return (a.length === 2 && isFinite(a[0]) && isFinite(a[1])) ? a : null;
    }).filter(Boolean);
    if (pts.length < 2) return "";
    var W = 100, H = 58;
    var x = function (t) { return (t - 30) / (90 - 30) * W; };
    var y = function (p) { return H - 6 - p / 100 * (H - 12); };
    var poly = pts.map(function (a) { return x(a[0]).toFixed(1) + "," + y(a[1]).toFixed(1); }).join(" ");
    var cur = (tempC != null && pctFan != null)
      ? '<circle cx="' + x(tempC).toFixed(1) + '" cy="' + y(pctFan).toFixed(1) + '" r="3" fill="#10b981"/>' : "";
    return '<div class="rp-curve"><svg viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none">'
      + '<line x1="0" y1="' + (H - 6) + '" x2="' + W + '" y2="' + (H - 6) + '" stroke="rgba(128,128,128,.25)" stroke-width=".5"/>'
      + '<polyline points="' + poly + '" fill="none" stroke="#14b8a6" stroke-width="1.8"/>' + cur + "</svg>"
      + '<div class="ax"><span>30°</span><span>60°</span><span>90°</span></div></div>';
  }

  function genOf(speed) {
    if (!speed) return null;
    if (/32/.test(speed)) return 5;
    if (/16/.test(speed)) return 4;
    if (/8\.0/.test(speed)) return 3;
    if (/5\.0/.test(speed)) return 2;
    if (/2\.5/.test(speed)) return 1;
    return null;
  }

  /* цель кривой оборотов при текущей температуре (для подписи в карточке) */
  function curveTarget(str, tempC) {
    var pts = String(str || "").split(",").map(function (s) {
      var a = s.split(":").map(Number);
      return (a.length === 2 && isFinite(a[0]) && isFinite(a[1])) ? a : null;
    }).filter(Boolean).sort(function (a, b) { return a[0] - b[0]; });
    if (!pts.length || tempC == null) return null;
    if (tempC <= pts[0][0]) return pts[0][1];
    for (var i = 0; i < pts.length - 1; i++)
      if (tempC >= pts[i][0] && tempC <= pts[i + 1][0])
        return Math.round(pts[i][1] + (pts[i + 1][1] - pts[i][1]) * (tempC - pts[i][0]) / (pts[i + 1][0] - pts[i][0]));
    return pts[pts.length - 1][1];
  }

  var builtLang = null;   // язык, на котором собран статический DOM
  function build() {
    var old = el("restrata-panel");
    if (old && old.parentNode) old.parentNode.removeChild(old);
    if (!document.getElementById("rp-style")) {
      var style = document.createElement("style");
      style.id = "rp-style";
      style.textContent = CSS;
      document.head.appendChild(style);
    }

    var view = el("view-monitor") || el("view-about") || document.querySelector("main") || document.body;
    var root = document.createElement("div");
    root.className = "rp";
    root.id = "restrata-panel";
    root.innerHTML =
      '<div class="rp-card" style="margin-bottom:14px">'
      + '<div class="rp-state"><strong style="font-size:15px">' + t("Model state") + "</strong>"
      + ['idle', 'unloaded', 'reading', 'generating', 'queued', 'error'].map(function (s) {
          return '<span class="rp-badge" data-s="' + s + '"><span class="d"></span>' + (stateName(s)) + "</span>";
        }).join("")
      + '<span class="rp-mode" id="rp-pill" style="margin-left:auto">—</span></div>'
      + '<div class="rp-sub" id="rp-state-lbl" style="font-size:13px;margin-top:10px">—</div>'
      + '<div class="rp-track"><i id="rp-state-bar"></i></div>'
      + '<div style="display:flex;align-items:center;gap:10px;margin-top:10px;flex-wrap:wrap">'
      + '<button class="rp-mode" id="rp-compact" style="cursor:pointer">' + t("Compact: on") + '</button>'
      + '<span class="rp-sub" id="rp-comp-note"></span>'
      + '<span class="rp-sub" id="rp-mstate" style="color:#d29922;display:none"></span></div></div>'
      + '<div class="rp-grid">'
      + sect(t("Engine"))
      + cardW("models", "w2", '<h3>' + ICON.model + " " + t("Models") + '</h3><div id="rp-models">—</div><div class="rp-sub" id="rp-models-note" style="color:#d29922"></div>')
      + cardW("speed", "w2", '<h3>' + t("Speed") + '</h3><div id="rp-speed" style="display:flex;justify-content:space-between;flex-wrap:wrap"><div><div class="rp-big">—</div><div class="rp-sub">" + t("Decode") + "</div></div><div style="text-align:right"><div class="rp-big">—</div><div class="rp-sub">" + t("Prefill") + "</div></div></div>')
      + cardW("ctx", "w2", '<h3>' + ICON.ctx + " " + t("Context") + '</h3><div id="rp-ctx">—</div>')
      + cardW("exp", "", '<h3>' + ICON.exp + " " + t("Experts") + '</h3><div id="rp-exp">—</div>')
      + cardW("swap", "", '<h3>' + ICON.ram + " " + t("Engine swap") + '</h3><div id="rp-swap">—</div>')
      + cardW("disk0", "", '<h3>' + t("Disk (read)") + '</h3><div id="rp-disk0">—</div>')
      + sect(t("GPU"))
      + cardW("gpu", "", '<h3>' + t("GPU load") + '</h3><div id="rp-gpu">—</div>')
      + cardW("vram", "", '<h3>' + t("VRAM") + '</h3><div id="rp-vram">—</div>')
      + cardW("temp", "", '<h3>' + t("GPU temp") + '</h3><div id="rp-temp">—</div>')
      + cardW("pow", "", '<h3>' + t("Power") + '</h3><div id="rp-pow">—</div>')
      + cardW("pcie", "", '<h3>PCIe</h3><div id="rp-pcie">—</div>')
      + cardW("fan", "", '<h3>' + ICON.fan + " " + t("GPU fan") + '</h3><div id=\"rp-fan\">—</div>')
      + sect(t("Host"))
      + cardW("cpu", "", '<h3>' + t("CPU") + '</h3><div id="rp-cpu">—</div>')
      + cardW("hram", "", '<h3>' + ICON.ram + " " + t("Host RAM") + '</h3><div id=\"rp-hram\">—</div>')
      + cardW("disks", "w4", '<h3>' + ICON.disk + " " + t("Disks · per-device (IOPS / MiB·s⁻¹ / %util, 2 s window)") + '</h3>'
        + '<table><thead>' + '<tr><th>' + t("Device") + '</th><th class="num">' + t("Read") + '</th><th class="num">' + t("Write") + '</th><th class="num">' + t("IOPS (R/W)") + '</th><th class="num">' + t("%util") + '</th></tr>' + '</thead><tbody id="rp-disks"></tbody></table>'
        + '<div class="rp-sub">' + t("Reading weights while generating must be ≈0. Sustained >80% util — bottleneck (OCCT Disk Test method).") + '</div>')
      + sect(t("Diagnostics"))
      + cardW("bfans", "w3", '<h3>' + ICON.fans + " " + t("Board fans (hwmon)") + '</h3>'
        + '<table><thead>' + '<tr><th>' + t("Chip") + '</th><th>' + t("Ch") + '</th><th class="num">RPM</th><th class="num">PWM</th><th>' + t("Mode") + '</th></tr>' + '</thead><tbody id="rp-bfans"></tbody></table>')
      + cardW("alerts", "w3", '<h3>' + ICON.al + " " + t("System alerts") + '</h3><div id=\"rp-alerts\"></div>'
        + '<div class="rp-sub">' + t("Thresholds: GPU ≥80° warn, ≥84° crit; engine swap >0.1 GiB; weight reads while generating.") + '</div>')
      + sect(t("Requests"))
      + cardW("reqs", "w6", '<h3>' + ICON.req + " " + t("Recent requests") + '</h3>'
        + '<table><thead>' + '<tr><th>' + t("Time") + '</th><th class="num">' + t("Prompt") + '</th><th class="num">' + t("Reused") + '</th><th class="num">' + t("Output") + '</th><th class="num">' + t("Decode t/s") + '</th><th class="num">' + t("Hit VRAM") + '</th><th>' + t("Status") + '</th><th class="num">' + t("Dur.") + '</th></tr>' + '</thead><tbody id="rp-reqs"></tbody></table>'
        + '<div class="rp-sub">' + t("Full prompt/answer texts and every timing — in the «Запросы» tab (built-in API monitor).") + '</div>')
      + "</div>"
      + '<div class="rp-sub" style="margin-top:12px">' + t("restrata sensors: web/panel-data.js (metrics-writer in the container, every 2 s) · native metrics: GET /metrics · fan curve: ./manage.sh fan-gpu (INSTALL §13.2).") + '</div>';
    view.appendChild(root);
    builtLang = langOf();
    return root;
  }
  function bindCompact() {
    var cb = el("rp-compact");
    if (cb) cb.onclick = function () {
      COMPACT = !COMPACT;
      try { localStorage.setItem("strata.compact", COMPACT ? "1" : "0"); } catch (e) {}
      applyCompact();
      if (D) renderPanel(D);
    };
  }
  function rebuildIfLang() {
    if (builtLang === langOf()) return;
    build(); applyCompact(); bindCompact();
  }

  function set(id, html, cls) {
    var n = el(id);
    if (!n) return;
    n.innerHTML = html;
    if (cls !== undefined) n.className = cls;
  }

  function badges(state) {
    for (var b in ({})) {}
    var list = document.querySelectorAll("#restrata-panel .rp-badge");
    for (var i = 0; i < list.length; i++)
      list[i].classList.toggle("on", list[i].getAttribute("data-s") === state);
    set("rp-pill", stateName(state));
  }

  function renderMetrics(m) {
    if (!m) return;
    var live = m.live || {}, eng = m.engine || {}, hw = m.hardware || {}, st = m.hardware_static || {};
    var state = live.state || (m.engine ? "idle" : "unloaded");
    badges(state);
    var lbl = state === "reading" && live.prompt_total
      ? t("Reading prompt… {0} / {1} tok.", fmt(live.prompt_read), fmt(live.prompt_total))
      : state === "generating" && live.generated !== undefined
        ? t("Generating… {0} / {1} tok. · {2} s", fmt(live.generated), fmt(live.max_tokens), fmt(live.elapsed_s, 1))
        : state === "idle" ? t("Waiting for a request") : (live.phase || stateName(state) || state);
    set("rp-state-lbl", lbl);
    var bar = el("rp-state-bar");
    if (bar) bar.style.width = (live.generated && live.max_tokens ? pct(live.generated, live.max_tokens)
      : state === "reading" && live.prompt_total ? pct(live.prompt_read, live.prompt_total) : 0) + "%";

    set("rp-speed", '<div style="display:flex;gap:12px"><div style="flex:1"><div class="rp-big">'
      + (live.tok_s ? fmt(live.tok_s, 1) : "—") + '</div><div class="rp-sub" style="margin-top:4px">' + t("Decode") + '</div></div>'
      + '<div style="flex:1;text-align:right"><div class="rp-big">' + (live.prefill_tok_s_mean ? fmt(live.prefill_tok_s_mean) : "—")
      + '</div><div class="rp-sub" style="margin-top:4px">' + t("Prefill") + '</div></div></div>');
    set("rp-gpu", '<div class="rp-big">' + fmt(hw.gpu_util) + "<small>%</small></div><div class=\"rp-sub\">" + (st.gpu_name || "AMD Radeon") + "</div>"
      + '<div class="rp-spark">' + sparkHTML(pushS("gpu", hw.gpu_util || 0), colorOf("teal")) + "</div>");
    var vMemU = hw.gpu_mem_used, vMemT = hw.gpu_mem_total;
    if (!vMemU && D && D.gpu && D.gpu[0]) { vMemU = D.gpu[0].vram_used_gib; vMemT = D.gpu[0].vram_total_gib; }
    if (vMemU > 1e8) { vMemU = vMemU / 1073741824; vMemT = (vMemT || 0) / 1073741824; }  // байты -> GiB
    else if (vMemU > 0) { vMemU = vMemU / 1024; vMemT = (vMemT || 0) / 1024; }           // МиБ -> GiB
    set("rp-vram", vMemU ? '<div class="rp-big">' + fmt(vMemU, 1) + "<small>/ " + fmt(vMemT, 0) + " GiB</small></div>"
      + '<div class="rp-lvl"><i style="width:' + pct(vMemU, vMemT).toFixed(0) + '%"></i></div>' : "—");
    MK.vramPct = vMemU && vMemT ? pct(vMemU, vMemT) : 0;
    var dsum = 0; var dd = wholeDisks((D && D.disks) || []); for (var di = 0; di < dd.length; di++) dsum += dd[di].r_mibs;
    var drM = dsum > 0.05 ? dsum : (hw.disk_read ? (hw.disk_read > 1e7 ? hw.disk_read / 1048576 : hw.disk_read) : null);
    MK.util = hw.gpu_util || 0; MK.drM = drM || 0; MK.pow = hw.gpu_power || 0; MK.powLimit = hw.gpu_power_limit || 0;
    MK.active = state === "reading" || state === "generating" || state === "queued" || state === "loading";
    set("rp-disk0", '<div class="rp-big">' + fmt(drM, 1) + "<small>" + t("MiB/s") + "</small></div><div class=\"rp-sub\">" + t("read · target ≈0 while generating") + "</div>"
      + '<div class="rp-spark">' + sparkHTML(pushS("disk", drM || 0), colorOf("blue")) + "</div>");
    set("rp-pow", '<div class="rp-big">' + fmt(hw.gpu_power) + "<small>Вт</small></div><div class=\"rp-sub\">" + t("limit {0} W", hw.gpu_power_limit ? fmt(hw.gpu_power_limit) : "—") + "</div>"
      + '<div class="rp-spark">' + sparkHTML(pushS("pow", hw.gpu_power || 0), colorOf("green")) + "</div>");

    /* контекст */
    var ctx = eng.max_context || m.cache_max_tokens || 0;
    var cached = live.reused || 0, reading = live.prompt_read || 0, ans = live.generated || 0;
    var used = cached + reading + ans, free = Math.max(0, ctx - used);
    var seg = function (v) { return (100 * v / ctx).toFixed(2) + " " + (100 - 100 * v / ctx).toFixed(2); };
    MK.ctxUsed = used; MK.ctxTotal = ctx;
    set("rp-ctx", ctx ? '<div class="rp-donut"><svg viewBox="0 0 42 42">'
      + '<circle r="15.9" cx="21" cy="21" fill="none" stroke="rgba(128,128,128,.2)" stroke-width="5"/>'
      + '<circle r="15.9" cx="21" cy="21" fill="none" stroke="#10b981" stroke-width="5" stroke-dasharray="' + seg(cached) + '" transform="rotate(-90 21 21)"/>'
      + '<circle r="15.9" cx="21" cy="21" fill="none" stroke="#0d9488" stroke-width="5" stroke-dasharray="' + seg(reading) + '" transform="rotate(-90 21 21)"/>'
      + '<circle r="15.9" cx="21" cy="21" fill="none" stroke="#3b82f6" stroke-width="5" stroke-dasharray="' + seg(ans) + '" transform="rotate(-90 21 21)"/>'
      + '<text x="21" y="20" text-anchor="middle" font-size="7" font-weight="700" fill="currentColor">' + fmt(100 * used / ctx) + "%</text>"
      + '<text x="21" y="27" text-anchor="middle" font-size="3.4" fill="rgba(128,128,128,.8)">' + fmt(used) + " / " + fmt(ctx / 1000) + "K</text></svg>"
      + '<div class="lg">'
      + '<div class="l"><span><span class="sw" style="background:#10b981"></span>Cached</span><b>' + fmt(cached) + "</b></div>"
      + '<div class="l"><span><span class="sw" style="background:#0d9488"></span>Reading</span><b>' + fmt(reading) + "</b></div>"
      + '<div class="l"><span><span class="sw" style="background:#3b82f6"></span>Answer</span><b>' + fmt(ans) + "</b></div>"
      + '<div class="l"><span><span class="sw" style="background:rgba(128,128,128,.35)"></span>Free</span><b>' + fmt(free) + "</b></div>"
      + "</div></div>" : "—");

    /* недавние запросы: записи history сервера — поля time/finish/duration_s/
       decode_tok_s/hit_rate (см. server.py, native Monitor renders the same).
       finish: stop|length|cancel|disconnect|error|timeout */
    var FINISH = { stop: "Done", length: "Max tokens", cancel: "Stopped", disconnect: "Closed", error: "Error", timeout: "Timeout" };
    var reqs = (m.requests || []).slice(0, 8);
    set("rp-reqs", reqs.length ? reqs.map(function (r) {
      var tm = typeof r.time === "number" ? new Date(r.time * 1000).toLocaleTimeString()
             : (typeof r.started_at === "number" ? new Date(r.started_at * 1000).toLocaleTimeString() : "—");
      var st = r.finish !== undefined && r.finish !== null ? t(FINISH[r.finish] || String(r.finish))
             : (r.state ? (stateName(r.state)) : "—");
      var dec = typeof r.decode_tok_s === "number" ? fmt(r.decode_tok_s, 1)
              : (r.timings && typeof r.timings.predicted_n === "number" && r.timings.predicted_ms > 0
                ? fmt(r.timings.predicted_n / (r.timings.predicted_ms / 1000), 1) : "—");
      var dur = typeof r.duration_s === "number" ? fmt(r.duration_s, 1) + " " + t("s")
              : (typeof r.wallclock_s === "number" ? fmt(r.wallclock_s, 1) + " " + t("s") : "—");
      var hit = r.hit_rate != null ? (r.hit_rate * 100).toFixed(1) + "%" : "—";
      return "<tr" + (r.finish === "error" ? ' class="hot"' : "") + '><td>' + tm
        + '</td><td class="num">' + fmt(r.prompt_tokens)
        + '</td><td class="num">' + j(r.reused)
        + '</td><td class="num">' + j(r.output_tokens)
        + '</td><td class="num">' + dec
        + '</td><td class="num">' + hit
        + "</td><td>" + st
        + '</td><td class="num">' + dur + "</td></tr>";
    }).join("") : '<tr><td colspan="8" style="color:var(--muted,rgba(128,128,128,.8))">' + t("No requests yet") + "</td></tr>");
  }

  function renderPanel(d) {
    if (!d) return;
    var g = (d.gpu || [])[0] || {}, s = d.strata || {}, h = d.host || {}, cpu = d.cpu || {};
    var fg = ((d.fans || {}).gpu || [])[0], f = fg ? ((fg.fans || [])[0] || {}) : {};
    var e = s.experts || {};

    /* Турбина: главный показатель — процент вентилятора (PWM); тахометр на
       Radeon Pro VII / MI50 часто читает 0 — показываем честно вторично. */
    var pctFan = f.pwm !== undefined && f.pwm !== null ? Math.round(100 * f.pwm / 255) : null;
    set("rp-fan", (pctFan !== null
      ? '<div class="rp-fanrow"><span class="rp-big">' + pctFan + "<small>%</small></span>"
        + '<span class="rpm">' + (f.rpm ? fmt(f.rpm) + " RPM" : t("tacho 0 (no response)")) + "</span></div>"
        + '<div class="rp-sub"><span class="rp-mode' + (f.mode === "manual" ? " manual" : "") + '">'
        + (f.mode === "manual" ? t("curve") : t("auto")) + "</span> · " + (fg.chip || "amdgpu")
        + (d.fan_curve ? " · " + t("curve target {0}%", curveTarget(d.fan_curve, g.temp_c)) : "") + "</div>"
        + (d.fan_curve ? fanCurveSVG(d.fan_curve, g.temp_c, pctFan) : "")
      : '<div class="rp-big">—</div><div class="rp-sub">' + t("no fan table in VBIOS (common on MI50) — see INSTALL §13.2") + '</div>'));

    /* CPU по ядрам (дельта /proc/stat, как HWiNFO) */
    var cores = cpu.cores_pct || [];
    set("rp-cpu", '<div class="rp-big">' + fmt(cpu.total_pct) + "<small>%</small></div>"
      + '<div class="rp-sub">' + (cpu.model || "CPU") + (cpu.threads ? " · " + t("{0} threads", cpu.threads) : "") + "</div>"
      + '<div class="rp-cores">' + cores.map(function (v, i) {
          var hot = v > 80;
          return '<div class="c' + (hot ? " hot" : "") + '"><div class="b"><i style="height:' + Math.min(100, v) + '%"></i></div>'
            + '<div class="n">' + Math.round(v) + "</div></div>";
        }).join("") + "</div>"
      + '<div class="rp-spark">' + sparkHTML(pushS("cpu", cpu.total_pct || 0), colorOf("teal")) + "</div>");

    /* GPU temp: edge (большое) + junction/mem плитками (как в LACT) */
    function tTile(v, k) { return '<div class="t"><div class="v">' + (v !== undefined ? fmt(v) + "°" : "—") + '</div><div class="k">' + k + "</div></div>"; }
    var triple = '<div class="rp-triple">' + tTile(g.temp_c, "edge") + tTile(g.temp2_c, "junction") + tTile(g.temp3_c, "mem") + "</div>";
    var tEdge = g.temp_c !== undefined ? g.temp_c : (M && M.hardware && M.hardware.gpu_temp);
    if (tEdge === undefined) tEdge = S.temp && S.temp.length ? S.temp[S.temp.length - 1] : undefined;
    set("rp-temp", '<div class="rp-big">' + fmt(tEdge) + "<small>°C</small></div>" + triple
      + (tEdge !== undefined ? '<div class="rp-spark">' + sparkHTML(pushS("temp", tEdge), colorOf("amber"), [0, 100]) + "</div>"
        + '<div class="rp-scale"><span>0°C</span><span>100°C</span></div>' : ""));

    /* PCIe из sysfs link (GPU-Z: 4.0 @ x16) */
    var pSpd = g.link_speed, pW = g.link_width, pGen = genOf(pSpd);
    if (!pGen && M && M.hardware_static && M.hardware_static.pcie_gen) { pGen = M.hardware_static.pcie_gen; pSpd = pSpd || ""; }
    set("rp-pcie", pGen ? '<div class="rp-big mid">Gen' + pGen + (pW ? " <small>" + pW.replace("x", "x") + "</small>" : "") + "</div>"
      + '<div class="rp-sub">' + (pSpd || "") + (pW ? " · " + pW : "") + " · " + t("sysfs current_link") : '<div class="rp-big">—</div><div class="rp-sub">' + t("sysfs link unavailable") + '</div>');

    /* Hero Throughput (в духе майа-дашборда): decode последнего запроса из
       done-строки (#62), prefill — из сводки движка; без данных — live-вид
       из renderMetrics остаётся. */
    var liveSpeed = M && M.live || {};
    var liveActive = (liveSpeed.state === "generating" && liveSpeed.tok_s > 0)
      || (liveSpeed.state === "reading" && liveSpeed.prefill_tok_s_mean > 0);
    if (!liveActive && (s.decode_tps != null || s.prefill_tps != null)) {
      var dec2 = s.decode_tps;
      set("rp-speed",
        '<div class="rp-hero">'
        + '<div class="rp-hero-num">' + (dec2 != null ? fmt(dec2, 1) : "—") + "</div>"
        + '<div class="rp-hero-side">'
        + '<div class="rp-hero-unit">tok/s</div>'
        + '<div class="rp-sub">' + t("decode · last request") + "</div>"
        + '<div class="rp-hero-pf">' + t("Prefill") + " <b>"
        + (s.prefill_tps != null ? fmt(s.prefill_tps, 1) : "—") + "</b> tok/s</div>"
        + "</div></div>"
        + '<div class="rp-hero-st"><span class="rp-dot' + (s.loaded ? "" : " off") + '"></span>'
        + (s.loaded ? t("Ready") : t("Loading")) + " · " + (s.model || "—")
        + (s.max_context ? " • " + Math.round(s.max_context / 1024) + "K ctx" : "")
        + (s.last_gen_toks != null
          ? " · " + t("last answer: {0} tok • {1} s", fmt(s.last_gen_toks, 0), fmt(s.last_gen_s || 0, 1))
          : "")
        + "</div>"
        + '<div class="rp-hstats">'
        + '<div><span>' + t("Time per token") + "</span><b>"
        + (dec2 ? fmt(1000 / dec2, 1) + " ms" : "—") + "</b></div>"
        + '<div><span>VRAM hit</span><b>'
        + (s.expert_hit_pct != null ? fmt(s.expert_hit_pct, 1) + "%" : "—") + "</b></div>"
        + '<div><span>' + t("Requests") + "</span><b>"
        + (s.done_count != null ? fmt(s.done_count, 0) : "—") + "</b></div>"
        + "</div>");
    }
    /* Где живут эксперты: сегмент-бар VRAM/RAM/SSD + легенда с GiB
       (GiB/эксперта — из строки вытеснения, писатель #62). */
    var gib = s.expert_gib;
    var gibL = function (v) { return gib ? " · " + fmt(v * gib, 1) + " GiB" : ""; };
    set("rp-exp", e.total
      ? '<div class="rp-big">' + fmt(e.vram) + "<small>/ " + fmt(e.total) + "</small></div>"
        + '<div class="rp-sub">' + fmt(e.ram) + " " + t("in RAM (mlock) · on disk {0}", j(e.disk))
        + (s.expert_hit_pct ? " · hit " + fmt(s.expert_hit_pct, 1) + "%" : "") + "</div>"
        + '<div class="rp-stack">'
        + '<i class="s-vram" style="width:' + pct(e.vram, e.total).toFixed(0) + '%"></i>'
        + '<i class="s-ram" style="width:' + pct(e.ram, e.total).toFixed(0) + '%"></i>'
        + '<i class="s-ssd" style="width:' + pct(e.disk, e.total).toFixed(0) + '%"></i>'
        + "</div>"
        + '<div class="rp-stack-lg">'
        + '<span class="k"><span class="sw" style="background:linear-gradient(90deg,#22d3ee,#a855f7)"></span>VRAM <b>'
        + fmt(e.vram) + gibL(e.vram) + "</b></span>"
        + '<span class="k"><span class="sw" style="background:#f59e0b"></span>RAM <b>'
        + fmt(e.ram) + gibL(e.ram) + "</b></span>"
        + '<span class="k"><span class="sw" style="background:#64748b"></span>SSD <b>'
        + fmt(e.disk) + gibL(e.disk) + "</b></span>"
        + "</div>"
      : '<div class="rp-big">—</div><div class="rp-sub">' + t("no data — is the writer running?") + '</div>');

    set("rp-hram", h.ram_total_gib
      ? '<div class="rp-big">' + fmt(h.ram_avail_gib, 1) + "<small>" + t("GiB free") + "</small></div>"
        + '<div class="rp-sub">' + t("of {0} GiB · load {1}", fmt(h.ram_total_gib, 0), j(h.loadavg)) + "</div>"
        + '<div class="rp-lvl blue"><i style="width:' + pct(h.ram_used_pct, 100).toFixed(0) + '%"></i></div>'
      : "—");
    set("rp-swap", '<div class="rp-big">' + fmt(s.vmswap_gib || 0, 2) + "<small>GiB</small></div>"
        + '<div class="rp-sub">' + t("VmSwap · mlock {0} GiB", s.vmlck_gib !== undefined ? fmt(s.vmlck_gib, 1) : "—") + "</div>"
      + '<div class="rp-lvl' + ((s.vmswap_gib || 0) > 0.1 ? " amber" : "") + '"><i style="width:' + Math.min(100, (s.vmswap_gib || 0) * 100) + '%"></i></div>');

    var disks = wholeDisks(d.disks || []);
    set("rp-disks", disks.length ? disks.map(function (x) {
      return "<tr" + (x.util_pct > 80 ? ' class="hot"' : "") + "><td>" + x.dev + '</td><td class="num">' + fmt(x.r_mibs, 1)
        + " " + t("MiB/s") + '</td><td class="num">' + fmt(x.w_mibs, 1) + " " + t("MiB/s") + '</td><td class="num">' + fmt(x.r_iops) + " / " + fmt(x.w_iops)
        + '</td><td class="num">' + fmt(x.util_pct, 1) + "%</td></tr>";
    }).join("") : '<tr><td colspan="5" style="color:var(--muted,rgba(128,128,128,.8))">' + t("idle — quiet while generating") + '</td></tr>');

    var bf = (d.fans || {}).board || [];
    set("rp-bfans", bf.length ? bf.map(function (c) {
      return (c.fans || []).map(function (x) {
        return "<tr><td>" + c.chip + "</td><td>" + x.fan + '</td><td class="num">' + j(x.rpm) + '</td><td class="num">'
          + (x.pwm === undefined ? "—" : Math.round(100 * x.pwm / 255) + "%") + '</td><td><span class="rp-mode'
          + (x.mode === "manual" ? " manual" : "") + '">' + (x.mode === "manual" ? t("manual") : x.mode === "auto" ? t("auto") : "—") + "</span></td></tr>";
      }).join("");
    }).join("") : '<tr><td colspan="5" style="color:var(--muted,rgba(128,128,128,.8))">' + t("chips not found — on the host: sensors-detect + modprobe nct6775/it87 (INSTALL §13.3)") + "</td></tr>");


    /* junction — главный датчик для алертов и подсветки (на Vega 20 он hottest) */
    var tHot = g.temp2_c !== undefined ? g.temp2_c : (g.temp_c !== undefined ? g.temp_c : (M && M.hardware && M.hardware.gpu_temp) || 0);
    var al = [];
    if ((s.vmswap_gib || 0) > 0.1) al.push(["warn", t("Engine is swapping ({0} GiB) — decode will stall: free RAM or lower STRATA_CONV_CACHE_MIB.", fmt(s.vmswap_gib, 2))]);
    var rd = null; for (var i = 0; i < disks.length; i++) if (disks[i].r_mibs > 50) { rd = disks[i]; break; }
    if (rd && s.experts && s.experts.vram) al.push(["warn", t("Heavy disk reads ({0} {1} MiB/s) with the model loaded — check --lock-experts.", rd.dev, fmt(rd.r_mibs, 1))]);
    if (tHot >= 84) al.push(["bad", t("GPU {0}°C (junction) — stop the load; after it cools: ./manage.sh fan-gpu 80 (§13.2).", fmt(tHot))]);
    else if (tHot >= 80) al.push(["warn", t("GPU hot: {0}°C (junction) — raise the fan speed (§13.2).", fmt(tHot))]);
    if (g.temp_c && g.temp_c >= 60 && f.rpm === 0) al.push(["bad", t("Fan stalled (0 RPM) at {0}°C — check the fan connector (§13.2).", g.temp_c)]);

    /* подсветка карточек по порогам (рамки warn/crit) + компактный режим простоя */
    markc("temp", "crit", tHot >= 84); markc("temp", "warn", tHot >= 80 && tHot < 84);
    markc("vram", "crit", MK.vramPct >= 99); markc("vram", "warn", MK.vramPct >= 95 && MK.vramPct < 99);
    markc("pow", "warn", MK.powLimit > 0 && MK.pow >= 0.9 * MK.powLimit);
    markc("swap", "crit", (s.vmswap_gib || 0) > 1); markc("swap", "warn", (s.vmswap_gib || 0) > 0.1 && (s.vmswap_gib || 0) <= 1);
    markc("disks", "warn", disks.some(function (x) { return x.util_pct > 80; }));
    markc("exp", "warn", !!(e.disk > 0));
    var alCrit = false, alWarn = false;
    for (var ai = 0; ai < al.length; ai++) { if (al[ai][0] === "bad") alCrit = true; else alWarn = true; }
    markc("alerts", "crit", alCrit); markc("alerts", "warn", alWarn && !alCrit);
    var idle = {
      gpu: MK.util < 5,
      disk0: MK.drM < 1,
      pow: MK.pow < 30,
      fan: pctFan === null || pctFan < 10,
      swap: (s.vmswap_gib || 0) < 0.01,
      ctx: !MK.ctxTotal || MK.ctxUsed / MK.ctxTotal < 0.01,
      disks: disks.length ? disks.every(function (x) { return x.util_pct < 5 && x.r_mibs + x.w_mibs < 1; }) : true,
      bfans: (function () {
        var bf = ((D && D.fans) || {}).board || [];
        for (var bi = 0; bi < bf.length; bi++) { var fs = bf[bi].fans || [];
          for (var fj = 0; fj < fs.length; fj++) if (fs[fj].pwm !== undefined && 100 * fs[fj].pwm / 255 >= 15) return false; }
        return true;
      })()
    };
    var hiddenN = 0;
    for (var nn in idle) { var on = COMPACT && idle[nn] && !MK.active; markc(nn, "idle", on); if (on) hiddenN++; }
    set("rp-comp-note", hiddenN ? t("hidden while idle: {0}", hiddenN) : "");

    set("rp-alerts", al.length ? al.map(function (a) {
      return '<div class="rp-alert ' + a[0] + '">⚠ ' + a[1] + "</div>";
    }).join("") : '<div class="rp-alert ok">✓ ' + t("All nominal — temperatures and fans within range, disks quiet.") + "</div>");
  }

  function render() {
    rebuildIfLang();
    try { renderMetrics(M); } catch (e) { console.error("restrata: renderMetrics:", e); mstate(t("metrics render error: {0}", (e && e.message) || e)); }
    try { renderPanel(D); } catch (e2) { console.error("restrata: renderPanel:", e2); }
  }

  /* API-ключ — то же хранилище, что у родного веба (Настройки → ключ);
     перечитываем перед каждым опросом: сохранили в Настройках — панель подхватит без перезагрузки.
     Пока своего ключа нет — дефолт сервера (1234, см. STRATA_API_TOKEN в compose). */
  function apiKeyOf() {
    try { var k = sessionStorage.getItem("strata.monitor.key"); if (k) return k; } catch (e) {}
    try { k = JSON.parse(localStorage.getItem("strata.apikey") || '""') || ""; } catch (e) { k = ""; }
    return k || "1234";
  }
  function mstate(msg) {
    var t = el("rp-mstate");
    if (t) { t.innerHTML = msg || ""; t.style.display = msg ? "" : "none"; }
  }
  var mPolling = false;

  /* --- менеджер моделей: нативные GET /api/models, POST /api/models/load|unload --- */
  var MODELS = null;          // последний ответ /api/models
  var MODELS_BUSY = null;     // id модели, для которой идёт load/unload
  var MODELS_NOTE = "";       // последняя ошибка load/unload
  var modelsTick = 0;
  var MODEL_ST = { available: "Available", unavailable: "Unavailable", loading: "Loading", loaded: "Loaded", unloaded: "Unloaded" };
  function problemText(p) {
    if (!p) return "";
    if (langOf() !== "ru") return p;
    var rules = [
      [/no engine here runs a '([^']+)' model/, "нет движка для backend «{0}»"],
      [/engine is missing|engine .*not found/i, "движок не найден"],
      [/tokenizer/i, "токенизатор не найден"],
      [/model file/i, "файл модели не найден"],
    ];
    for (var i = 0; i < rules.length; i++) if (rules[i][0].test(p)) {
      var m = p.match(rules[i][0]);
      return m[1] ? rules[i][1].replace("{0}", m[1]) : rules[i][1];
    }
    return p; // неизвестная формулировка — показать как есть (EN)
  }
  function fmtParams(n) {
    if (typeof n !== "number" || !n) return null;
    if (n >= 1e9) return fmt(n / 1e9, 1) + "B";
    if (n >= 1e6) return fmt(n / 1e6, 0) + "M";
    return fmt(n, 0);
  }
  function fmtCtx(n) {
    if (typeof n !== "number" || !n) return null;
    return n >= 1024 ? Math.round(n / 1024) + "k" : String(n);
  }
  function renderModels() {
    var root = el("rp-models"), note = el("rp-models-note");
    if (!root) return;
    if (note) { note.textContent = MODELS_NOTE || ""; note.style.display = MODELS_NOTE ? "" : "none"; }
    if (!MODELS || !MODELS.models || !MODELS.models.length) {
      root.innerHTML = "—";
      if (note) note.textContent = MODELS ? t("no models found") : "";
      return;
    }
    root.innerHTML = MODELS.models.map(function (m) {
      var st = m.status || "available";
      var stCls = st === "loaded" ? " ok" : st === "loading" ? " amber" : st === "unavailable" ? " dim" : "";
      var meta = [];
      var prm = fmtParams(m.params_total);
      if (prm) meta.push(prm + (m.params_active && m.params_active !== m.params_total ? " (" + fmtParams(m.params_active) + " act.)" : ""));
      if (m.quantization) meta.push(m.quantization);
      if (m.context) meta.push(t("ctx {0}", fmtCtx(m.context)));
      if (m.multimodal) meta.push(t("multimodal"));
      if (m.size_label) meta.push(m.size_label);
      var btn = "";
      if (MODELS_BUSY === m.id) btn = '<span class="rp-sub">' + t("working…") + "</span>";
      else if (st === "loaded") btn = '<button class="rp-mode" data-unload="' + m.id + '">' + t("Unload") + "</button>";
      else if (st === "available" || st === "unloaded") btn = '<button class="rp-mode" data-load="' + m.id + '">' + t("Load") + "</button>";
      return '<div style="display:flex;align-items:center;gap:8px;margin:6px 0;flex-wrap:wrap">'
        + '<strong style="font-size:14px">' + (m.current ? "● " : "") + (m.display_name || m.id) + "</strong>"
        + '<span class="rp-mode' + stCls + '">' + t(MODEL_ST[st] || st) + "</span>"
        + btn + "</div>"
        + '<div class="rp-sub" style="margin-left:2px">' + meta.join(" · ") + "</div>"
        + (st === "unavailable" && m.problem ? '<div class="rp-sub" style="color:#d29922">' + problemText(m.problem) + "</div>" : "");
    }).join("");
    root.onclick = function (ev) {
      var b = ev.target;
      while (b && b !== root && !(b.getAttribute && b.getAttribute("data-load") || b.getAttribute && b.getAttribute("data-unload"))) b = b.parentNode;
      if (!b || b === root) return;
      if (b.getAttribute("data-load")) modelAction(b.getAttribute("data-load"), "load");
      else modelAction(b.getAttribute("data-unload"), "unload");
    };
  }
  function apiHdrs(post) {
    var h = {};
    if (post) h["Content-Type"] = "application/json";
    var k = apiKeyOf();
    if (k) h["Authorization"] = "Bearer " + k;
    return h;
  }
  function pollModels(force) {
    if (!force && MODELS_BUSY) return;
    fetch("api/models", { cache: "no-store", headers: apiHdrs(false) })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (x) { MODELS = x; renderModels(); })
      .catch(function () { if (!MODELS) { MODELS = { models: [] }; renderModels(); } });
  }
  function modelAction(id, kind) {
    if (MODELS_BUSY) return;
    MODELS_BUSY = id;
    renderModels();
    fetch("api/models/" + kind, { method: "POST", headers: apiHdrs(true), body: JSON.stringify({ model: id }) })
      .then(function (r) { return r.json().then(function (x) { return { ok: r.ok, status: r.status, body: x }; }); })
      .then(function (res) {
        MODELS_BUSY = null;
        if (!res.ok) {
          var e0 = res.body && res.body.error;
          var msg = (e0 && (typeof e0 === "string" ? e0 : e0.message))
            || (res.body && res.body.status === "busy" ? t("engine busy — wait for the current request to finish") : "")
            || (res.body && (res.body.detail || res.body.message))
            || ("HTTP " + res.status);
          MODELS_NOTE = t("model {0}: {1} failed — {2}", id, kind, msg);
        } else MODELS_NOTE = "";
        pollModels(true);
        renderModels();
      })
      .catch(function (e) {
        MODELS_BUSY = null;
        MODELS_NOTE = t("model {0}: {1} failed — {2}", id, kind, (e && e.message) || e);
        renderModels();
      });
  }
  function pollMetrics() {
    if (mPolling) return;                      // сервер медленный — не копим запросы
    mPolling = true;
    var ctl = new AbortController(), tmr = setTimeout(function () { ctl.abort(); }, 8000);
    var hdrs = {}, k = apiKeyOf();
    if (k) hdrs["Authorization"] = "Bearer " + k;
    fetch("metrics", { cache: "no-store", signal: ctl.signal, headers: hdrs })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (x) { clearTimeout(tmr); mPolling = false; M = x; mstate(""); render(); })
      .catch(function (e) {
        clearTimeout(tmr); mPolling = false;
        // Не выдаём последнее live-значение за актуальное после обрыва опроса.
        M = null; render();
        var m = (e && e.name === "AbortError") ? t("server did not respond within 8 s (under load?)") : ((e && e.message) || String(e));
        mstate(t("live metrics unavailable: {0}", m) + (String(m).indexOf("401") >= 0
          ? " " + t("server uses a non-default API key (1234): save yours in the Settings tab — the panel picks it up without reload") : ""));
      });
  }
  function pollPanel() {
    var sc = document.createElement("script");
    sc.src = "web/panel-data.js?t=" + Date.now();
    sc.onload = function () {
      document.body.removeChild(sc);
      if (window.PANEL_DATA) {
        miss = 0;
        if (window.PANEL_DATA.ts !== (D && D.ts)) { D = window.PANEL_DATA; render(); }
      } else if (++miss === 3) {
        set("rp-fan", '<div class="rp-big">—</div><div class="rp-sub">' + t("no data: /web/panel-data.js is empty — is the writer running?") + '</div>');
      }
    };
    sc.onerror = function () {
      document.body.removeChild(sc);
      if (++miss === 3) set("rp-fan", '<div class="rp-big">—</div><div class="rp-sub">' + t("no data: /web/panel-data.js is not served") + "</div>");
    };
    document.body.appendChild(sc);
  }

  function tabRouter() {
    /* generic-роутер вкладок: гарантия переключения и для добавленных нами
       вкладок (Настройки), и если родной app.js когда-нибудь изменится */
    var nav = document.querySelector(".st-tabs");
    if (!nav || nav.dataset.rpRouter) return;
    nav.dataset.rpRouter = "1";
    nav.addEventListener("click", function (ev) {
      var t = ev.target;
      while (t && t !== nav && !(t.classList && t.classList.contains("st-tab"))) t = t.parentNode;
      if (!t || t === nav) return;
      var name = t.getAttribute("data-tab"), sec = name && el("view-" + name);
      if (!sec) return;
      var tabs = document.querySelectorAll(".st-tab"), views = document.querySelectorAll("main > section.view");
      for (var i = 0; i < tabs.length; i++) tabs[i].setAttribute("aria-selected", String(tabs[i] === t));
      for (var k = 0; k < views.length; k++) views[k].hidden = (views[k] !== sec);
    });
  }

  function init() {
    if (el("restrata-panel")) return;
    build();
    applyCompact();
    bindCompact();
    var lsel = document.getElementById("lang");
    if (lsel && lsel.addEventListener) lsel.addEventListener("change", rebuildIfLang);
    tabRouter();
    pollMetrics(); pollPanel(); pollModels(true);
    setInterval(pollMetrics, POLL_MS);
    setInterval(pollPanel, POLL_MS);
    setInterval(function () { pollModels(true); }, POLL_MS * 6);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
