/* restrata: вкладка «Система» внутри родного веба PolyStrata (:8085).
 *
 * Загружается тегом <script src="web/panel.js">, который добавляет
 * scripts/patch-native-web.py в serve/web/index.html. Данные берёт из
 * web/panel-data.js — файл `window.PANEL_DATA = {...}`, который раз в 2 с
 * обновляет metrics-writer.py ВНУТРИ контейнера restrata (родный сервер
 * сам раздаёт этот файл как статику /web/panel-data.js — никаких прокси
 * и вторых портов).
 *
 * Блок добавляется в конец вкладки «О программе» (id view-about — как в
 * serve/web/index.html); если секция не найдена — в конец <main>.
 */
(function () {
  "use strict";
  var POLL_MS = 2000;
  var data = null;

  function el(tag, cls, html) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html !== undefined) e.innerHTML = html;
    return e;
  }
  function j(v) { return (v === undefined || v === null) ? "—" : v; }

  var css = el("style");
  css.textContent = [
    ".rp{margin-top:18px;border-top:1px solid rgba(128,128,128,.25);padding-top:14px}",
    ".rp h2{font-size:16px;margin:0 0 10px;font-weight:600}",
    ".rp .rp-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}",
    ".rp .rp-card{border:1px solid rgba(128,128,128,.25);border-radius:10px;padding:10px 12px;min-height:64px}",
    ".rp .rp-card h3{font-size:11px;opacity:.65;margin:0 0 6px;text-transform:uppercase;letter-spacing:.04em}",
    ".rp .rp-big{font-size:22px;font-weight:600;line-height:1.1}",
    ".rp .rp-big small{font-size:12px;font-weight:400;opacity:.6;margin-left:4px}",
    ".rp .rp-sub{font-size:12px;opacity:.7;margin-top:6px}",
    ".rp .rp-bar{height:6px;border-radius:3px;background:rgba(128,128,128,.25);margin-top:8px;overflow:hidden}",
    ".rp .rp-bar i{display:block;height:100%;border-radius:3px}",
    ".rp table{width:100%;border-collapse:collapse;font-size:13px;margin-top:6px}",
    ".rp td,.rp th{padding:3px 6px;text-align:left;border-bottom:1px solid rgba(128,128,128,.15)}",
    ".rp th{opacity:.6;font-weight:500;font-size:11px;text-transform:uppercase}",
    ".rp .rp-warn{color:#d29922}.rp .rp-bad{color:#e5534b}.rp .rp-ok{color:#2ea043}",
    ".rp .rp-alert{border:1px solid #d2992255;background:#d2992215;border-radius:8px;padding:8px 12px;margin-top:10px;font-size:13px}",
    ".rp .rp-alert.rp-bad-alert{border-color:#e5534b55;background:#e5534b15}",
    ".rp .rp-dim{opacity:.6}",
  ].join("\n");
  document.head.appendChild(css);

  function bar(pct, cls) {
    return '<div class="rp-bar"><i class="' + (cls || "") + '" style="width:' + Math.max(0, Math.min(100, pct)) + '%"></i></div>';
  }

  function build() {
    var host = document.getElementById("view-about") || document.querySelector("main") || document.body;
    var root = el("div", "rp");
    root.id = "restrata-panel";
    root.innerHTML = '<h2>Система · restrata (MI50)</h2>'
      + '<div class="rp-grid">'
      + '<div class="rp-card"><h3>GPU</h3><div class="rp-big" id="rp-gpu">—</div><div class="rp-sub" id="rp-gpu-sub">—</div></div>'
      + '<div class="rp-card"><h3>Турбина GPU</h3><div class="rp-big" id="rp-fan">—</div><div class="rp-sub" id="rp-fan-sub">RPM · PWM · режим</div></div>'
      + '<div class="rp-card"><h3>Эксперты</h3><div class="rp-big" id="rp-exp">—</div><div class="rp-sub" id="rp-exp-sub">в VRAM / RAM (mlock)</div></div>'
      + '<div class="rp-card"><h3>RAM хоста</h3><div class="rp-big" id="rp-ram">—</div><div class="rp-sub" id="rp-ram-sub">—</div></div>'
      + '</div>'
      + '<div class="rp-grid" style="margin-top:10px">'
      + '<div class="rp-card" style="grid-column:1/-1"><h3>Диски: IOPS / МиБ·с⁻¹ / %util (окно 2 с, методика OCCT Disk Test)</h3>'
      + '<table><thead><tr><th>Устройство</th><th>Чтение</th><th>Запись</th><th>IOPS (R/W)</th><th>%util</th></tr></thead>'
      + '<tbody id="rp-disks"><tr class="rp-dim"><td colspan="5">ожидаю данные…</td></tr></tbody></table></div>'
      + '<div class="rp-card" style="grid-column:1/-1"><h3>Вентиляторы платы (hwmon)</h3>'
      + '<table><thead><tr><th>Чип</th><th>Канал</th><th>RPM</th><th>PWM</th><th>Режим</th></tr></thead>'
      + '<tbody id="rp-bfans"><tr class="rp-dim"><td colspan="5">ожидаю данные…</td></tr></tbody></table></div>'
      + '</div>'
      + '<div id="rp-alerts"></div>'
      + '<div class="rp-sub" style="margin-top:10px">Источник: web/panel-data.js — пишет metrics-writer внутри контейнера restrata (обновление 2 с). Кривая турбины: ./manage.sh fan-gpu, §13 INSTALL.md.</div>';
    host.appendChild(root);
    return root;
  }

  function setBig(id, html) { var n = document.getElementById(id); if (n) n.innerHTML = html; }
  function setSub(id, text) { var n = document.getElementById(id); if (n) n.textContent = text; }

  function render(d) {
    var g = (d.gpu || [])[0] || {};
    if (g.vram_total_gib) {
      var pct = 100 * g.vram_used_gib / g.vram_total_gib;
      setBig("rp-gpu", g.vram_used_gib.toFixed(2) + "<small>/ " + g.vram_total_gib.toFixed(1) + " GiB</small>") ;
      setSub("rp-gpu-sub", j(g.temp_c) + "°C · " + j(g.power_w) + " Вт · " + pct.toFixed(0) + "% VRAM");
    }
    var fg = ((d.fans || {}).gpu || [])[0];
    var f = fg ? ((fg.fans || [])[0] || {}) : {};
    if (f.rpm !== undefined) {
      setBig("rp-fan", f.rpm ? f.rpm + "<small>RPM</small>" : "—");
      setSub("rp-fan-sub", (f.pwm !== undefined ? Math.round(100 * f.pwm / 255) + "% PWM · " : "") +
        (f.mode === "manual" ? "ручной" : f.mode === "auto" ? "авто (VBIOS)" : "—") + " · " + j(fg.chip));
    }
    var e = (d.strata || {}).experts || {};
    if (e.vram !== undefined && e.total) {
      setBig("rp-exp", e.vram + "<small>/ " + e.ram + " / " + j(e.disk) + "</small>");
      setSub("rp-exp-sub", "в VRAM / в RAM (mlock) / на диске · всего " + e.total +
        ((d.strata || {}).expert_hit_pct ? " · hit " + d.strata.expert_hit_pct + "%" : ""));
    }
    var h = d.host || {};
    if (h.ram_total_gib) {
      setBig("rp-ram", j(h.ram_avail_gib) + "<small>GiB свободно</small>");
      setSub("rp-ram-sub", "всего " + h.ram_total_gib + " GiB · load " + j(h.loadavg) + " · swap " + j((d.strata || {}).vmswap_gib) + " GiB (движок)");
    }
    var disks = d.disks || [];
    var tb = document.getElementById("rp-disks");
    if (tb) tb.innerHTML = disks.length ? disks.map(function (x) {
      return "<tr" + (x.util_pct > 80 ? ' class="rp-warn"' : "") + "><td>" + x.dev + "</td><td>" + x.r_mibs + " МиБ/с</td><td>" +
        x.w_mibs + " МиБ/с</td><td>" + x.r_iops + " / " + x.w_iops + "</td><td>" + x.util_pct + "%</td></tr>";
    }).join("") : '<tr class="rp-dim"><td colspan="5">простой — при генерации так и должно быть</td></tr>';
    var bf = (d.fans || {}).board || [];
    var bt = document.getElementById("rp-bfans");
    if (bt) bt.innerHTML = bf.length ? bf.map(function (c) {
      return (c.fans || []).map(function (x) {
        return "<tr><td>" + c.chip + "</td><td>" + x.fan + "</td><td>" + j(x.rpm) + "</td><td>" +
          (x.pwm === undefined ? "—" : Math.round(100 * x.pwm / 255) + "%") + "</td><td>" +
          (x.mode === "manual" ? "ручной" : x.mode === "auto" ? "авто" : "—") + "</td></tr>";
      }).join("");
    }).join("") : '<tr class="rp-dim"><td colspan="5">чипы не найдены — на хосте: sensors-detect + modprobe nct6775/it87 (INSTALL §13.3)</td></tr>';

    var al = [];
    var s = d.strata || {};
    if ((s.vmswap_gib || 0) > 0.1) al.push(["", "Движок свопится (" + s.vmswap_gib + " GiB) — decode просядет: освободите RAM или уменьшите STRATA_CONV_CACHE_MIB."]);
    var rd = disks.filter(function (x) { return x.r_mibs > 50; })[0];
    if (rd && s.experts && s.experts.vram) al.push(["", "Активное чтение диска (" + rd.dev + " " + rd.r_mibs + " МиБ/с) при загруженной модели — проверьте --lock-experts."]);
    if (g.temp_c >= 84) al.push(["bad", "GPU " + g.temp_c + "°C — остановите нагрузку; после остывания: ./manage.sh fan-gpu 80 (§13.2)."]);
    else if (g.temp_c >= 80) al.push(["", "GPU горячо: " + g.temp_c + "°C — поднимите обороты турбины (§13.2)."]);
    if (g.temp_c && g.temp_c >= 60 && f.rpm === 0) al.push(["bad", "Турбина стоит (0 RPM) при " + g.temp_c + "°C — проверьте разъём вентилятора (§13.2)."]);
    var ab = document.getElementById("rp-alerts");
    if (ab) ab.innerHTML = al.map(function (a) {
      return '<div class="rp-alert' + (a[0] === "bad" ? " rp-bad-alert" : "") + '">⚠ ' + a[1] + "</div>";
    }).join("");
  }

  var missCount = 0;
  function poll() {
    var sc = document.createElement("script");
    sc.src = "web/panel-data.js?t=" + Date.now();
    sc.onload = function () {
      sc.parentNode.removeChild(sc);
      if (window.PANEL_DATA) {
        missCount = 0;
        if (window.PANEL_DATA.ts !== (data && data.ts)) { data = window.PANEL_DATA; render(data); }
      } else if (++missCount === 3) {
        setSub("rp-fan-sub", "данных нет: /web/panel-data.js пуст — writer не запущен?");
      }
    };
    sc.onerror = function () {
      sc.parentNode.removeChild(sc);
      if (++missCount === 3) setSub("rp-fan-sub", "данных нет: /web/panel-data.js не отдается сервером");
    };
    document.body.appendChild(sc);
  }

  function init() {
    if (document.getElementById("restrata-panel")) return;
    build();
    poll();
    setInterval(poll, POLL_MS);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
