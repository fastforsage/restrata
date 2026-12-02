/* restrata: API-монитор, встроенный во вкладку «Запросы» (бывшая внешняя страница /api-monitor).
 * Источники: GET /api/requests[?id=] (нужен "api_monitor": true), GET /v1/status, GET /api/health, POST /load /unload.
 * Ключ и тема — те же, что у родного веба (sessionStorage strata.monitor.key / localStorage strata.apikey / strata.theme).
 * Опрос 2 с, но только пока вкладка видима; при выключенном мониторе — карточка «как включить». */
(function () {
  "use strict";
  var root = document.getElementById("am-root");
  if (!root || root.dataset.am) return;
  root.dataset.am = "1";

  /* ---------- утилиты ---------- */
  function h(tag, attrs, kids) {
    var e = document.createElement(tag);
    (attrs || []).forEach(function (a) {
      if (a[0] === "text") e.textContent = a[1];
      else if (a[0] === "html") e.innerHTML = a[1];
      else if (a[0].slice(0, 2) === "on") e[a[0]] = a[1];
      else e.setAttribute(a[0], a[1]);
    });
    (kids || []).forEach(function (k) { e.appendChild(k); });
    return e;
  }
  function el(id) { return document.getElementById(id); }
  function text(id, v) { var e = el(id); if (e && e.textContent !== String(v)) e.textContent = String(v); }
  /* --- локализация: следует выбору языка родного веба (Настройки → Language); RU-словарь, остальные языки → EN --- */
  function langOf() {
    try { if (window.StrataI18n && window.StrataI18n.lang) return window.StrataI18n.lang; } catch (e) {}
    try { return JSON.parse(localStorage.getItem("strata.lang") || '"en"') || "en"; } catch (e) { return "en"; }
  }
  var RU = {
    "Done": "готов", "Error": "ошибка", "Cancelled": "отменён", "Disconnected": "обрыв",
    "Queued": "в очереди", "Reading": "чтение", "Generating": "генерация", "Loading": "загрузка",
    "API monitor is off": "API-монитор выключен",
    "It keeps the prompts and answers of the last 100 requests in memory, so it is off by default. Enable: <code>\"api_monitor\": true</code> in the model config (<code>strata-&lt;model&gt;.json</code>) or the <code>--api-monitor</code> flag, then <code>./manage.sh restart</code>.":
      "Он держит в памяти промпты и ответы последних 100 запросов, поэтому по умолчанию выключен. Включить: <code>\"api_monitor\": true</code> в конфиге модели (<code>strata-&lt;модель&gt;.json</code>) или флаг <code>--api-monitor</code>, затем <code>./manage.sh restart</code>.",
    "Model": "Модель", "Requests": "Запросов", "Activity": "Активность",
    "Last duration": "Последняя длит.", "Avg decode, tok/s": "Средняя decode, т/с",
    "Load": "Загрузить", "Unload": "Выгрузить", "Key": "Ключ", "Save": "Сохранить",
    "API key (stored in this browser): ": "API-ключ (хранится в этом браузере): ",
    "not needed": "не нужен",
    "Search: id, path, model…": "Поиск: id, путь, модель…",
    "All": "Все", "Active": "Активные", "Completed": "Завершённые", "Errors": "Ошибки",
    "Cancelled requests": "Отменённые", "Disconnects": "Обрывы",
    "Select a request on the left — prompt, answer and timings will appear here.":
      "Выберите запрос слева — промпт, ответ и тайминги появятся здесь.",
    "Duration": "Длительность", "Weight load": "Загрузка весов", "Queue": "Очередь", "First token": "Первый токен",
    "Prompt, tokens": "Промпт, токенов", "Answer, tokens": "Ответ, токенов", "Decode, tok/s": "Decode, т/с", "Format": "Формат",
    "Prompt": "Промпт", "Answer": "Ответ", "Reasoning": "Рассуждения", "API response": "API-ответ",
    "Copy": "Копировать", "Copied": "Скопировано", "Click the text and copy it manually": "Кликните в текст и скопируйте вручную",
    "s": "с", "stream": "стрим",
    "Nothing matches the filter.": "Под фильтр ничего не попало.",
    "No requests yet — API calls will appear here.": "Запросов пока нет — вызовы API появятся здесь сами.",
    "Raw request body.": "Тело исходного запроса.",
    "Model answer. JSON is pretty-printed.": "Ответ модели. JSON отформатирован для читаемости.",
    "Separate reasoning stream (if enabled).": "Отдельный поток рассуждений (если включён).",
    "API response body.": "Тело ответа API.",
    "Streaming answer: the text is in «Answer» (and in the request error, if any).":
      "Стриминговый ответ: текст — в «Ответ» (и в ошибке запроса, если есть).",
    "Empty.": "Пусто.",
    " · capture truncated at 256K chars (the API answer was not cut)": " · захват обрезан на 256K символов (ответ API не урезался)",
    "Request evicted from history (last 100 kept).": "Запрос вытеснен из истории (хранится 100).",
    "{0} active": "{0} активных", "will load on the next request": "загрузится по следующему запросу", "none": "нет",
    "Live · updated {0}": "Живой поток · обновлено {0}",
    "Offline · retry in 2 s": "Отключено · повтор через 2 с",
    "Loading…": "Загрузка…", "Unloading…": "Выгрузка…",
    "Monitor is off — see the card above.": "Монитор выключен — см. карточку выше.",
    "Off (api_monitor: false)": "Выключено (api_monitor: false)",
    "JSON": "JSON"
  };
  function t(en) {
    var s = langOf() === "ru" ? (RU[en] || en) : en;
    for (var i = 1; i < arguments.length; i++) s = s.replace("{" + (i - 1) + "}", String(arguments[i]));
    return s;
  }
  var STATE_EN = { completed: "Done", done: "Done", error: "Error", cancelled: "Cancelled",
                   disconnected: "Disconnected", queued: "Queued", reading: "Reading",
                   generating: "Generating", loading: "Loading" };
  function stateName(s) { return t(STATE_EN[s] || s); }
  var seconds = function (n) { return typeof n === "number" ? n.toFixed(2) + " " + t("s") : "—"; };
  var speed = function (n) { return typeof n === "number" ? n.toFixed(1) : "—"; };
  var active = function (r) { return ["completed", "error", "disconnected", "cancelled"].indexOf(r.state) < 0; };
  function averageDecodeSpeed(rows) {
    var tokens = 0, ms = 0, i, t;
    for (i = 0; i < rows.length; i++) {
      t = rows[i].timings; if (!t) continue;
      if (typeof t.predicted_n === "number" && typeof t.predicted_ms === "number" && t.predicted_n >= 2 && t.predicted_ms > 0) { tokens += t.predicted_n; ms += t.predicted_ms; }
    }
    return ms > 0 ? tokens / (ms / 1000) : null;
  }
  var apiKey = "";
  try { apiKey = sessionStorage.getItem("strata.monitor.key") || ""; } catch (e) {}
  try { apiKey = apiKey || JSON.parse(localStorage.getItem("strata.apikey") || '""'); } catch (e) {}
  if (!apiKey) apiKey = "1234"; // дефолт сервера (STRATA_API_TOKEN в compose); сервер без ключа просто игнорирует Bearer
  async function api(path, body) {
    var response = await fetch(path, { cache: "no-store",
      headers: Object.assign({}, apiKey ? { Authorization: "Bearer " + apiKey } : {},
        body !== undefined ? { "Content-Type": "application/json" } : {}),
      body: body !== undefined ? JSON.stringify(body) : undefined, method: body !== undefined ? "POST" : "GET" });
    var value = await response.json().catch(function () { return {}; });
    if (!response.ok) {
      if (response.status === 401) { el("am-auth").hidden = false; }
      throw new Error((value.error && value.error.message) || ("HTTP " + response.status));
    }
    return value;
  }

  /* ---------- стили (scoped, цвета — из темы родного веба) ---------- */
  var CSS = [
    ".am{font:13px/1.45 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}",
    ".am .am-top{display:flex;flex-wrap:wrap;align-items:center;gap:10px 22px;border:1px solid var(--line,rgba(128,128,128,.25));border-radius:16px;padding:14px 18px;background:var(--card,rgba(128,128,128,.06));margin-bottom:14px}",
    ".am .am-top .k{font-size:10.5px;color:var(--muted,rgba(128,128,128,.8));text-transform:uppercase;letter-spacing:.08em}",
    ".am .am-top .v{font-size:17px;font-weight:700}",
    ".am .am-top .v.loaded{color:#10b981}.am .am-top .v.busy{color:#3b82f6}",
    ".am .am-spacer{flex:1}",
    ".am button{font:inherit;cursor:pointer}",
    ".am .am-btn{padding:7px 14px;border-radius:10px;border:1px solid var(--line,rgba(128,128,128,.3));background:transparent;color:inherit}",
    ".am .am-btn.primary{background:#10b981;border-color:#10b981;color:#fff}",
    ".am .am-btn:disabled{opacity:.45;cursor:default}",
    ".am .am-filters{display:flex;gap:10px;margin-bottom:12px}",
    ".am .am-input{padding:7px 10px;border-radius:10px;border:1px solid var(--line,rgba(128,128,128,.3));background:transparent;color:inherit;font:inherit}",
    ".am .am-search{flex:1}",
    ".am .am-split{display:flex;gap:14px;align-items:flex-start}",
    ".am .am-list{width:340px;flex:none;display:flex;flex-direction:column;gap:8px;max-height:520px;overflow:auto}",
    ".am .am-detail{flex:1;min-width:0}",
    "@media (max-width:900px){.am .am-split{flex-direction:column}.am .am-list{width:100%;max-height:300px}}",
    ".am .am-req{display:block;width:100%;text-align:left;padding:10px 12px;border-radius:12px;border:1px solid var(--line,rgba(128,128,128,.25));background:var(--card,rgba(128,128,128,.06));color:inherit}",
    ".am .am-req.selected{border-color:#10b981}",
    ".am .am-req .row{display:flex;justify-content:space-between;gap:8px;font-weight:600}",
    ".am .am-req .endpoint{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;margin-top:3px}",
    ".am .am-req .meta{font-size:11.5px;color:var(--muted,rgba(128,128,128,.8))}",
    ".am .tag{padding:1px 9px;border-radius:999px;font-size:11px;border:1px solid var(--line,rgba(128,128,128,.35));color:var(--muted,rgba(128,128,128,.9))}",
    ".am .tag.completed,.am .tag.done{color:#10b981;border-color:#10b981}",
    ".am .tag.error{color:#ef4444;border-color:#ef4444}",
    ".am .tag.generating,.am .tag.reading,.am .tag.loading,.am .tag.queued{color:#3b82f6;border-color:#3b82f6}",
    ".am .am-card{border:1px solid var(--line,rgba(128,128,128,.25));border-radius:16px;padding:14px 18px;background:var(--card,rgba(128,128,128,.06))}",
    ".am .am-facts{display:grid;grid-template-columns:repeat(4,1fr);gap:8px 16px;margin:10px 0}",
    ".am .am-facts .k{font-size:10.5px;color:var(--muted,rgba(128,128,128,.8));text-transform:uppercase;letter-spacing:.06em}",
    ".am .am-facts .v{font-weight:600}",
    ".am .am-panes{display:flex;gap:6px;margin:12px 0 8px}",
    ".am .am-panes button{padding:5px 12px;border-radius:999px;border:1px solid var(--line,rgba(128,128,128,.3));background:transparent;color:var(--muted,rgba(128,128,128,.9))}",
    ".am .am-panes button[aria-selected=\"true\"]{color:inherit;border-color:currentColor;font-weight:600}",
    ".am pre{white-space:pre-wrap;word-break:break-word;font:12px/1.5 ui-monospace,Menlo,Consolas,monospace;max-height:420px;overflow:auto;padding:12px;border-radius:12px;background:rgba(128,128,128,.08);margin:0}",
    ".am .am-note{font-size:11.5px;color:var(--muted,rgba(128,128,128,.8));margin-top:6px}",
    ".am .am-err{padding:10px 14px;border-radius:12px;border:1px solid #ef4444;color:#ef4444;margin-bottom:12px;font-size:13px}",
    ".am .am-empty{padding:18px;text-align:center;color:var(--muted,rgba(128,128,128,.8));border:1px dashed var(--line,rgba(128,128,128,.3));border-radius:12px}",
    ".am .am-auth{display:flex;gap:8px;margin-top:10px}"
  ].join("\n");
  var st = document.createElement("style"); st.textContent = CSS; document.head.appendChild(st);

  /* ---------- DOM ---------- */
  function stat(label, id) {
    return h("div", [], [h("div", [["class", "k"], ["text", label]]), h("div", [["class", "v"], ["id", id], ["text", "—"]])]);
  }
    var records = [], selected = null, detail = null, pane = "input", state = null,
        stamp = "", operating = false, actionError = "", off = null;
  var builtLang = null;   // язык, на котором собран статический DOM
  /* ---------- состояние и рендер ---------- */

  function list() {
    var q = el("am-search").value.toLowerCase(), f = el("am-filter").value || "all";
    var visible = records.filter(function (r) {
      return (r.id + " " + r.path + " " + r.model).toLowerCase().includes(q) &&
             (f === "all" || (f === "active" ? active(r) : r.state === f));
    });
    var nextStamp = JSON.stringify([visible.map(function (r) { return r.id + r.state + r.wallclock_s; }), selected]);
    if (stamp === nextStamp) return;
    stamp = nextStamp;
    var focusId = document.activeElement && document.activeElement.dataset.request;
    var box = el("am-requests"); box.replaceChildren();
    if (!visible.length) {
      box.appendChild(h("div", [["class", "am-empty"], ["text", records.length ? t("Nothing matches the filter.") : t("No requests yet — API calls will appear here.")]]));
    }
    visible.forEach(function (r) {
      var btn = h("button", [["class", "am-req" + (selected === r.id ? " selected" : "")], ["dataset.request", r.id], ["aria-pressed", String(selected === r.id)]], [
        h("div", [["class", "row"]], [
          h("span", [["text", new Date(r.started_at * 1000).toLocaleTimeString()]]),
          h("span", [["class", "tag " + r.state], ["text", stateName(r.state)]])
        ]),
        h("div", [["class", "endpoint"], ["text", "POST " + r.path]]),
        h("div", [["class", "meta"], ["text", r.id + " · " + seconds(r.wallclock_s) + " · " + (r.stream ? t("stream") : t("JSON")) + (r.http_status ? " · HTTP " + r.http_status : "")]])
      ]);
      btn.onclick = async function () { selected = r.id; detail = null; list(); await showDetail(); };
      box.appendChild(btn);
      if (focusId === r.id) btn.focus({ preventScroll: true });
    });
  }
  function content() {
    if (!detail) return;
    var PANE_HINT = { input: t("Raw request body."), output: t("Model answer. JSON is pretty-printed."),
                    reasoning: t("Separate reasoning stream (if enabled)."), response: t("API response body.") };
    var value = detail[pane] || (pane === "output" && detail.stream ? t("Streaming answer: the text is in «Answer» (and in the request error, if any).") : t("Empty."));
    if (pane === "output") { try { value = JSON.stringify(JSON.parse(value), null, 2); } catch (e) {} }
    text("am-content", value);
    text("am-content-note", PANE_HINT[pane] + (detail[pane + "_truncated"] ? t(" · capture truncated at 256K chars (the API answer was not cut)") : ""));
  }
  async function showDetail() {
    if (!selected) return;
    var id = selected;
    var value = await api("/api/requests?id=" + encodeURIComponent(id)).catch(function () { return null; });
    if (selected !== id || !value) { if (!value) { text("am-content", t("Request evicted from history (last 100 kept).")); } return; }
    detail = value; el("am-selection").hidden = false; el("am-no-selection").hidden = true;
    text("am-detail-title", value.id + " · " + value.path);
    text("am-detail-status", stateName(value.state));
    el("am-detail-status").className = "tag " + value.state;
    text("am-detail-time", new Date(value.started_at * 1000).toLocaleString());
    text("am-detail-wall", seconds(value.wallclock_s ?? ((Date.now() / 1000) - value.started_at)));
    text("am-detail-load", seconds(value.load_s)); text("am-detail-queue", seconds(value.queue_s)); text("am-detail-first", seconds(value.first_token_s));
    text("am-detail-prompt", (value.usage && (value.usage.prompt_tokens ?? value.usage.input_tokens)) || "—");
    text("am-detail-tokens", (value.usage && (value.usage.completion_tokens ?? value.usage.output_tokens)) || "—");
    text("am-detail-speed", speed(value.timings && value.timings.predicted_per_second));
    text("am-detail-format", value.response_format || "text");
    el("am-detail-error").hidden = !value.error; text("am-detail-error", value.error ? value.error.message : "");
    content();
  }
  async function refresh() {
    rebuildIfLang();
    try {
      var results = await Promise.all([api("/v1/status"), api("/api/requests")]);
      var status = results[0], history = results[1];
      state = status; records = history.requests || [];
      status.loaded = history.loaded; status.auto_load = history.auto_load;
      if (selected && !records.some(function (r) { return r.id === selected; })) {
        selected = detail = null; el("am-selection").hidden = true; el("am-no-selection").hidden = false;
      }
      var inflight = Math.max(status.activity.in_flight || 0, records.filter(active).length);
      var loading = records.some(function (r) { return r.state === "loading"; });
      text("am-model", status.model || "—");
      el("am-model").className = "v " + (inflight || loading ? "busy" : status.loaded ? "loaded" : "");
      text("am-count", records.length);
      text("am-active", inflight ? t("{0} active", inflight) : status.auto_load ? t("will load on the next request") : t("none"));
      var last = records.filter(function (r) { return !active(r); })[0];
      text("am-wall", last ? seconds(last.wallclock_s) : "—");
      text("am-speed", speed(averageDecodeSpeed(records.filter(function (r) { return !active(r); }))));
      el("am-load").disabled = operating || Boolean(inflight) || status.loaded;
      el("am-unload").disabled = operating || Boolean(inflight) || !status.loaded;
      list(); if (selected) await showDetail();
      text("am-updated", t("Live · updated {0}", new Date().toLocaleTimeString()));
      if (!operating) { el("am-error").hidden = !actionError; text("am-error", actionError); }
    } catch (error) {
      text("am-updated", t("Offline · retry in 2 s"));
      el("am-error").hidden = false; text("am-error", error.message);
      el("am-load").disabled = el("am-unload").disabled = true;
    }
  }
  async function control(load) {
    actionError = ""; operating = true;
    el("am-load").disabled = el("am-unload").disabled = true;
    text("am-model", load ? t("Loading…") : t("Unloading…"));
    try { await api(load ? "/load" : "/unload", {}); el("am-error").hidden = true; }
    catch (error) { actionError = error.message; }
    finally { operating = false; await refresh(); }
  }
  function renderOff() {
    el("am-off-card").hidden = false; el("am-live").hidden = true;
    el("am-requests").replaceChildren(h("div", [["class", "am-empty"], ["text", t("Monitor is off — see the card above.")]]));
    el("am-no-selection").hidden = true;
    text("am-updated", t("Off (api_monitor: false)"));
  }
  /* обработчики — на свежие узлы после каждой пересборки */

  function buildDom() {
    root.innerHTML = "";
    root.appendChild(h("div", [["class", "am"]], [
      h("div", [["class", "am-top"], ["id", "am-off-card"], ["hidden", "hidden"]], [
        h("div", [["style", "flex:1;min-width:240px"]], [
          h("div", [["class", "k"], ["text", t("API monitor is off")]]),
          h("div", [["class", "am-note"], ["html", t("It keeps the prompts and answers of the last 100 requests in memory, so it is off by default. Enable: <code>\"api_monitor\": true</code> in the model config (<code>strata-&lt;model&gt;.json</code>) or the <code>--api-monitor</code> flag, then <code>./manage.sh restart</code>.")]]),
        ])
      ]),
      h("div", [["class", "am-top"], ["id", "am-live"]], [
        stat(t("Model"), "am-model"), stat(t("Requests"), "am-count"), stat(t("Activity"), "am-active"),
        stat(t("Last duration"), "am-wall"), stat(t("Avg decode, tok/s"), "am-speed"),
        h("span", [["class", "am-spacer"]]),
        h("button", [["class", "am-btn"], ["id", "am-load"], ["text", t("Load")]]),
        h("button", [["class", "am-btn"], ["id", "am-unload"], ["text", t("Unload")]]),
        h("button", [["class", "am-btn"], ["id", "am-key"], ["text", t("Key")]])
      ]),
      h("form", [["class", "am-card am-auth"], ["id", "am-auth"], ["hidden", "hidden"]], [
        h("span", [["class", "k"], ["text", t("API key (stored in this browser): ")]]),
        h("input", [["class", "am-input"], ["id", "am-api-key"], ["type", "password"], ["autocomplete", "off"], ["placeholder", t("not needed")]]),
        h("button", [["class", "am-btn primary"], ["type", "submit"], ["text", t("Save")]])
      ]),
      h("div", [["class", "am-err"], ["id", "am-error"], ["hidden", "hidden"]]),
      h("div", [["class", "am-filters"]], [
        h("input", [["class", "am-input am-search"], ["id", "am-search"], ["placeholder", t("Search: id, path, model…")], ["oninput", ""]]),
        h("select", [["class", "am-input"], ["id", "am-filter"], ["onchange", ""]], [
          h("option", [["value", "all"], ["text", t("All")]]),
          h("option", [["value", "active"], ["text", t("Active")]]),
          h("option", [["value", "completed"], ["text", t("Completed")]]),
          h("option", [["value", "error"], ["text", t("Errors")]]),
          h("option", [["value", "cancelled"], ["text", t("Cancelled requests")]]),
          h("option", [["value", "disconnected"], ["text", t("Disconnects")]])
        ])
      ]),
      h("div", [["class", "am-split"]], [
        h("div", [["class", "am-list"], ["id", "am-requests"]]),
        h("div", [["class", "am-detail"]], [
          h("div", [["class", "am-empty"], ["id", "am-no-selection"], ["text", t("Select a request on the left — prompt, answer and timings will appear here.")]]),
          h("div", [["class", "am-card"], ["id", "am-selection"], ["hidden", "hidden"]], [
            h("div", [["style", "display:flex;align-items:center;gap:10px;flex-wrap:wrap"]], [
              h("span", [["id", "am-detail-title"], ["style", "font-weight:700"]]),
              h("span", [["class", "tag"], ["id", "am-detail-status"]]),
              h("span", [["class", "am-spacer"]]),
              h("span", [["class", "am-note"], ["id", "am-detail-time"]])
            ]),
            h("div", [["class", "am-facts"]], [
              stat(t("Duration"), "am-detail-wall"), stat(t("Weight load"), "am-detail-load"),
              stat(t("Queue"), "am-detail-queue"), stat(t("First token"), "am-detail-first"),
              stat(t("Prompt, tokens"), "am-detail-prompt"), stat(t("Answer, tokens"), "am-detail-tokens"),
              stat(t("Decode, tok/s"), "am-detail-speed"), stat(t("Format"), "am-detail-format")
            ]),
            h("div", [["class", "am-err"], ["id", "am-detail-error"], ["hidden", "hidden"], ["style", "margin-bottom:0"]]),
            h("div", [["class", "am-panes"], ["id", "am-panes"]], ["input", "output", "reasoning", "response"].map(function (p, i) {
              return h("button", [["data-pane", p], ["text", t({ input: "Prompt", output: "Answer", reasoning: "Reasoning", response: "API response" }[p])],
                ["aria-selected", i === 0 ? "true" : "false"]]);
            })),
            h("pre", [["id", "am-content"], ["text", ""]]),
            h("div", [["style", "display:flex;align-items:center;gap:10px"]], [
              h("div", [["class", "am-note am-spacer"], ["id", "am-content-note"]]),
              h("button", [["class", "am-btn"], ["id", "am-copy"], ["text", t("Copy")]])
            ])
          ])
        ])
      ]),
      h("div", [["class", "am-note"], ["id", "am-updated"], ["style", "margin-top:10px"], ["text", "—"]])
    ]));

    el("am-load").onclick = function () { control(true); };
    el("am-unload").onclick = function () { control(false); };
    el("am-key").onclick = function () { el("am-auth").hidden = !el("am-auth").hidden; if (!el("am-auth").hidden) el("am-api-key").focus(); };
    el("am-auth").onsubmit = async function (ev) {
      ev.preventDefault();
      apiKey = el("am-api-key").value.trim();
      if (!apiKey) apiKey = "1234";
      try { sessionStorage.setItem("strata.monitor.key", apiKey); } catch (e) {}
      el("am-auth").hidden = true; await refresh();
    };
    el("am-search").oninput = list; el("am-filter").onchange = list;
    Array.prototype.forEach.call(el("am-panes").children, function (b) {
      b.onclick = function () {
        pane = b.dataset.pane;
        Array.prototype.forEach.call(el("am-panes").children, function (x) { x.setAttribute("aria-selected", String(x === b)); });
        content();
      };
    });
    el("am-copy").onclick = async function () {
      try { await navigator.clipboard.writeText(el("am-content").textContent); text("am-copy", t("Copied")); setTimeout(function () { text("am-copy", t("Copy")); }, 1500); }
      catch (e) { text("am-copy", t("Click the text and copy it manually")); }
    };
    builtLang = langOf();
  }
  function rebuildIfLang() { if (builtLang !== langOf()) buildDom(); }
  buildDom();


  /* ---------- цикл ---------- */
  async function boot() {
    try {
      var health = await fetch("api/health", { cache: "no-store", headers: apiKey ? { Authorization: "Bearer " + apiKey } : {} })
        .then(function (r) { return r.json(); });
      off = health && health.api_monitor === false;
    } catch (e) { off = false; /* старый образ без флага — считаем включённым, решит /api/requests */ }
    if (off) { renderOff(); return; }
    try { await api("/api/requests"); } catch (e) { if (!el("am-auth").hidden) { renderOff(); return; } }
    await refresh();
  }
  setInterval(async function () {
    if (document.hidden || off) return;
    var sec = root.closest("section");
    if (sec && sec.hidden) return;
    if (records.length || state) await refresh();
  }, 2000);
  boot();
})();
