#!/usr/bin/env python3
"""Готовит локальную копию родного веба PolyStrata (serve/web) к встраиванию панели ReStrata.

Вызывается из manage.sh (web-patch и автоматически в start/restart):
  1) manage.sh извлекает serve/web из образа в ./web-native/ (docker create + cp),
     если её ещё нет или образ обновился (метка .image-id);
  2) этот скрипт делает остальное, идемпотентно:
       * брендинг: заголовок и логотип «PolyStrata» -> «ReStrata», внешние ссылки
         на оригинальный репозиторий убираются (остаётся одна благодарность в About);
       * вкладка «Запросы» (Requests): вместо карточки со ссылкой на внешнюю страницу
         /api-monitor — встроенный API-монитор (web/apimon.js);
       * новая вкладка «Настройки»: карточки Settings и Model settings переезжают
         из «О программе» (ids сохранены — родной app.js продолжает работать);
       * «О программе»: остаются факты о модели/железе/API-эндпоинтах + благодарность
         оригинальному проекту;
       * локали locales/*.json: строки PolyStrata -> ReStrata, новые ключи вкладок,
         удаляется ключ header.github (ссылки больше нет);
       * кладёт panel.js/apimon.js из scripts/ репозитория и стартовый panel-data.js
         (его дальше каждые 2 с перезаписывает metrics-writer.py в контейнере).

Все шаги необязательны: если якорь не найден (изменился апстрим), шаг
пропускается с предупреждением, остальные выполняются.

Запуск: python3 scripts/patch-native-web.py ./web-native
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import sys

from web_i18n_data import KEYS, CFG_HELP, STATIC_OVERLAY, MODELS_OVERLAY, BENCH_OVERLAY  # help-строки настроек + статические надписи + карточка скачивания + вкладка Benchmark (10 языков)

UPSTREAM_URL = "https://github.com/simplexai-labs/PolyStrata"
BRAND = "ReStrata"

SETTINGS_TAB = (
    '\n    <button class="st-tab" role="tab" id="tab-btn-settings" aria-controls="view-settings" '
    'aria-selected="false" data-tab="settings">\n'
    '      <svg class="st-icon st-icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3.2"/>'
    '<path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 '
    '1.7 1.7 0 0 0-1 1.55V21a2 2 0 1 1-4 0v-.09a1.7 1.7 0 0 0-1-1.55 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1 '
    '-2.83-2.83l.06-.06a1.7 1.7 0 0 0 .34-1.87 1.7 1.7 0 0 0-1.55-1H3a2 2 0 1 1 0-4h.09a1.7 1.7 0 0 0 1.55-1 '
    '1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 1.87.34h0a1.7 1.7 0 0 0 1-1.55V3a2 2 0 1 1 '
    '4 0v.09a1.7 1.7 0 0 0 1 1.55h0a1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87v0'
    'a1.7 1.7 0 0 0 1.55 1H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.55 1z"/></svg>'
    '<span data-i18n="tab.settings">Settings</span></button>'
)

# Благодарность оригиналу — обязательна (упоминание PolyStrata/simplexai-labs), ссылок в тексте нет
# (текст — data-i18n, перевод в LOCALE_OVERLAY на всех 10 языках; i18n.js apply() пишет textContent).
THANKS_CARD = (
    '\n      <div class="st-card">\n'
    '        <span class="card-title" data-i18n="about.thanks.title">Credits</span>\n'
    '        <p class="muted small" data-i18n="about.thanks.text">ReStrata is built on the PolyStrata engine and web '
    'by simplexai-labs — thank you for the great work. This build is adapted for gfx906 '
    'and extended with a monitoring panel (the Monitor tab).</p>\n'
    '      </div>'
)

REQUESTS_VIEW_NEW = (
    '\n    <!-- restrata: API-монитор встроен во вкладку (бывшая внешняя страница /api-monitor) -->\n'
    '    <div id="am-root"></div>\n'
    '    <div id="requests-on" style="display:none" hidden></div>\n'
    '    <div id="requests-off" style="display:none" hidden></div>\n'
)

# Скролл внутри вкладок: у родного веба body{overflow:hidden}, а скролл включён белым
# списком в app.css (`.view--monitor, .view--about, ... { overflow-y: auto }`). Наша
# вкладка Настроек в этот список не входит — без этого правила она обрезается по высоте.
# Кнопки Images/Experts скрываются CSS (не удаляются: апстримный app.js жёстко
# дереферсит и кнопки, и секции — удаление из DOM ломает переключение вкладок).
RESTATA_CSS = ('<style id="restrata-css">#view-settings,#view-models,#view-benchmark{overflow-y:auto}'
               '.st-tab[data-tab="images"],.st-tab[data-tab="experts"]{display:none!important}'
               '.models-list{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));margin-top:10px}'
               '.m-card{border:1px solid var(--line,rgba(128,128,128,.25));border-radius:12px;padding:12px 14px;background:var(--card,rgba(128,128,128,.06))}'
               '.m-card.current{border-color:#10b981}'
               '.m-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}'
               '.m-head strong{font-size:14px}'
               '.m-tag{font-size:10.5px;text-transform:uppercase;letter-spacing:.08em;border-radius:999px;padding:2px 8px;border:1px solid rgba(128,128,128,.35)}'
               '.m-tag.loaded{color:#10b981;border-color:#10b981}'
               '.m-tag.loading{color:#d29922;border-color:#d29922}'
               '.m-tag.unavailable{color:#f85149;border-color:#f85149}'
               '.m-chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}'
               '.m-chip{font-size:11px;border-radius:6px;padding:1px 7px;background:rgba(128,128,128,.15)}'
               '.m-est{margin-top:8px;font-size:12px;color:var(--muted,rgba(128,128,128,.8))}'
               '.m-actions{margin-top:10px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}'
               '.m-problem{margin-top:8px;font-size:12px;color:#d29922}'
               '.m-card{cursor:pointer}'
               '.m-card.open{border-color:#3b82f6}'
               '.m-desc-title{margin-top:10px;font-size:12px;font-weight:600}'
               '.m-desc{width:100%;border-collapse:collapse;margin-top:6px;font-size:12px;table-layout:fixed}'
               '.m-desc th,.m-desc td{text-align:left;vertical-align:top;padding:4px 6px;border-top:1px solid rgba(128,128,128,.2);word-break:break-all}'
               '.m-desc th{color:var(--muted,rgba(128,128,128,.8));font-weight:500;width:38%}'
               '.m-del{color:#f85149!important;border-color:rgba(248,81,73,.5)!important}'
               '#dl-presets.m-chips{display:block}'
               '.dl-table-wrap{width:100%;overflow-x:auto}'
               '.dl-table{width:100%;border-collapse:collapse;font-size:12px;min-width:860px}'
               '.dl-table th,.dl-table td{text-align:left;padding:6px 8px;border-top:1px solid rgba(128,128,128,.2);white-space:nowrap}'
               '.dl-table thead th{color:var(--muted,rgba(128,128,128,.8));font-weight:500;cursor:pointer;user-select:none}'
               '.dl-table thead th.sorted{color:#10b981}'
               '.dl-table tbody tr{cursor:pointer}'
               '.dl-table tbody tr:hover{background:rgba(128,128,128,.08)}'
               '.dl-table tbody tr.sel{background:rgba(16,185,129,.1);outline:1px solid #10b981}'
               '.dl-table .dl-t-name{white-space:normal;min-width:210px}'
               '.dl-t-sub{color:var(--muted,rgba(128,128,128,.8));font-size:11px;margin-top:2px;word-break:break-all}'
               '.dl-exists{color:#10b981;border-color:#10b981!important;margin-left:6px}'
               '#dl-desc{margin-top:10px}'
               '.dl-custom{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}'
               '.dl-custom .st-input{max-width:220px}'
               '.dl-row{display:flex;align-items:center;gap:10px;justify-content:space-between;margin-top:10px}'
               '.dl-bar{height:8px;border-radius:6px;background:rgba(128,128,128,.2);margin-top:8px;overflow:hidden}'
               '.dl-bar i{display:block;height:100%;width:0;background:#10b981;transition:width .5s}'
               '.bench-t{width:100%;border-collapse:collapse;font-size:12.5px;min-width:560px}'
               '.bench-t th,.bench-t td{text-align:left;padding:5px 8px;border-top:1px solid rgba(128,128,128,.2);white-space:nowrap}'
               '.bench-t thead th{color:var(--muted,rgba(128,128,128,.8));font-weight:500}'
               '</style>\n')

FAVICON_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
               '<rect width="32" height="32" rx="7" fill="#101614"/>'
               '<path fill="#10b981" fill-rule="evenodd" '
               'd="M10 7h7.5a5.5 5.5 0 0 1 2.9 10.2L24 25h-4.6l-3-6.5H13.5V25H10V7zm3.5 3.4v4.8h3.8'
               'a2.4 2.4 0 1 0 0-4.8h-3.8z"/></svg>\n')

LOCALE_DEFAULTS = {  # ключ -> (значение для ru-локали, значение для остальных) — fallback
    "tab.settings": ("Настройки", "Settings"),
    "tab.requests": ("Запросы", "Requests"),
    "tab.about": ("О программе", "About"),
    "about.thanks.title": ("Благодарность", "Credits"),
    "about.thanks.text": ("ReStrata построен на движке и вебе PolyStrata от simplexai-labs — спасибо за отличную "
                          "работу. Эта сборка адаптирована под gfx906 и дополнена панелью мониторинга "
                          "(вкладка «Монитор»).",
                          "ReStrata is built on the PolyStrata engine and web by simplexai-labs — thank you for the "
                          "great work. This build is adapted for gfx906 and extended with a monitoring panel "
                          "(the Monitor tab)."),
}

# Полные переводы добавленных нами строк — все 10 языков нативного веба (en,de,fr,es,ja,ko,pt,ru,zh,he).
LOCALE_OVERLAY = {  # базовые ключи (вкладки, благодарность); статические надписи доливаются ниже
    "en": {"tab.settings": "Settings", "tab.requests": "Requests", "tab.about": "About",
           "about.thanks.title": "Credits",
           "about.thanks.text": "ReStrata is built on the PolyStrata engine and web by simplexai-labs — thank you "
                                "for the great work. This build is adapted for gfx906 and extended with a "
                                "monitoring panel (the Monitor tab)."},
    "de": {"tab.settings": "Einstellungen", "tab.requests": "Anfragen", "tab.about": "Über",
           "about.thanks.title": "Danksagung",
           "about.thanks.text": "ReStrata basiert auf der Engine und dem Web von PolyStrata (simplexai-labs) — "
                                "danke für die großartige Arbeit. Diese Build ist für gfx906 angepasst und um "
                                "ein Monitoring-Panel (Tab „Monitor“) erweitert."},
    "fr": {"tab.settings": "Paramètres", "tab.requests": "Requêtes", "tab.about": "À propos",
           "about.thanks.title": "Remerciements",
           "about.thanks.text": "ReStrata s'appuie sur le moteur et le web de PolyStrata (simplexai-labs) — merci "
                                "pour cet excellent travail. Cette build est adaptée au gfx906 et enrichie d'un "
                                "panneau de surveillance (onglet Monitor)."},
    "es": {"tab.settings": "Ajustes", "tab.requests": "Peticiones", "tab.about": "Acerca de",
           "about.thanks.title": "Agradecimientos",
           "about.thanks.text": "ReStrata está construido sobre el motor y la web de PolyStrata (simplexai-labs) — "
                                "gracias por el gran trabajo. Esta compilación está adaptada a gfx906 y ampliada "
                                "con un panel de monitorización (pestaña Monitor)."},
    "ja": {"tab.settings": "設定", "tab.requests": "リクエスト", "tab.about": "このアプリについて",
           "about.thanks.title": "謝辞",
           "about.thanks.text": "ReStrata は simplexai-labs の PolyStrata エンジンとウェブを基盤にしています — 素晴らしい"
                                "仕事に感謝します。このビルドは gfx906 向けに適応し、監視パネル (Monitor タブ) を追加"
                                "しています。"},
    "ko": {"tab.settings": "설정", "tab.requests": "요청", "tab.about": "정보",
           "about.thanks.title": "감사",
           "about.thanks.text": "ReStrata는 simplexai-labs의 PolyStrata 엔진과 웹을 기반으로 합니다 — 훌륭한 작업에 "
                                "감사드립니다. 이 빌드는 gfx906에 맞게 조정되고 모니터링 패널(Monitor 탭)이 "
                                "추가되었습니다."},
    "pt": {"tab.settings": "Configurações", "tab.requests": "Solicitações", "tab.about": "Sobre",
           "about.thanks.title": "Agradecimentos",
           "about.thanks.text": "O ReStrata é construído sobre o motor e a web do PolyStrata (simplexai-labs) — "
                                "obrigado pelo excelente trabalho. Esta compilação é adaptada ao gfx906 e "
                                "ampliada com um painel de monitorização (aba Monitor)."},
    "ru": {"tab.settings": "Настройки", "tab.requests": "Запросы", "tab.about": "О программе",
           "about.thanks.title": "Благодарность",
           "about.thanks.text": "ReStrata построен на движке и вебе PolyStrata от simplexai-labs — спасибо за "
                                "отличную работу. Эта сборка адаптирована под gfx906 и дополнена панелью "
                                "мониторинга (вкладка «Монитор»)."},
    "zh": {"tab.settings": "设置", "tab.requests": "请求", "tab.about": "关于",
           "about.thanks.title": "致谢",
           "about.thanks.text": "ReStrata 基于 simplexai-labs 的 PolyStrata 引擎与网页构建 — 感谢他们的出色工作。"
                                "此构建针对 gfx906 适配，并增加了监控面板 (Monitor 标签页)。"},
    "he": {"tab.settings": "הגדרות", "tab.requests": "בקשות", "tab.about": "אודות",
           "about.thanks.title": "תודות",
           "about.thanks.text": "ReStrata נבנה על המנוע והאינטרנט של PolyStrata מאת simplexai-labs — תודה על "
                                "העבודה המצוינת. הבנייה הזו מותאמת ל-gfx906 ומורחבת בפאנל ניטור (לשונית Monitor)."},
}

# Вкладка «Модели»: карточки моделей с статусами, оценками VRAM/RAM и кнопками Load/Unload
# (в духе Models Infos конфигуратора strata-gfx906). HTML размечен data-i18n сразу;
# ключи tab.models / models.* — в STATIC_OVERLAY на всех 10 языках.
MODELS_NAV = (
    '\n    <button class="st-tab" role="tab" id="tab-btn-models" aria-controls="view-models" '
    'aria-selected="false" data-tab="models">\n'
    '      <svg class="st-icon st-icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="7" rx="2"/>'
    '<rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 8h.01M7 17h.01"/></svg>\n'
    '      <span data-i18n="tab.models">Models</span></button>'
)

MODELS_SECTION = (
    '\n  <!-- ============================ Models (restrata) ============================ -->\n'
    '  <section class="view view--models" id="view-models" role="tabpanel" aria-labelledby="tab-btn-models" hidden>\n'
    '    <div class="about">\n'
    '      <div class="st-card">\n'
    '        <div class="req-head"><span class="card-title" data-i18n="models.title">Models</span>\n'
    '        <button class="st-btn" id="models-refresh" type="button" data-i18n-title="models.refresh" title="Refresh">⟳</button></div>\n'
    '        <p class="muted small" data-i18n="models.hint">The loaded model answers every client; loading another one switches it for all of them.</p>\n'
    '        <div class="models-list" id="models-list"></div>\n'
    '        <p class="muted small" id="models-note" hidden></p>\n'
    '      </div>\n'
    '      <div class="st-card" id="dl-card">\n'
    '        <div class="req-head"><span class="card-title" data-i18n="dl.title">Download a model</span></div>\n'
    '        <p class="muted small" data-i18n="dl.hint">Pick a preset or paste any Hugging Face repo — the GGUF lands in the models directory and appears in the list above when done.</p>\n'
    '        <div class="muted small" id="dl-disk" hidden></div>\n'
    '        <div class="m-chips" id="dl-presets"></div>\n'
    '        <div id="dl-desc" hidden></div>\n'
    '        <div class="dl-custom">\n'
    '          <input class="st-input" id="dl-repo" placeholder="org/repo" data-i18n-placeholder="dl.repo.ph" autocomplete="off">\n'
    '          <input class="st-input" id="dl-file" placeholder="model.gguf" data-i18n-placeholder="dl.file.ph" autocomplete="off">\n'
    '          <button class="st-btn" id="dl-custom-start" type="button" data-i18n="dl.start">Download</button>\n'
    '        </div>\n'
    '        <div id="dl-progress" hidden>\n'
    '          <div class="dl-row"><strong id="dl-name"></strong>\n'
    '          <button class="st-btn" id="dl-cancel" type="button" data-i18n="dl.cancel">Cancel</button></div>\n'
    '          <div class="dl-bar"><i id="dl-bar"></i></div>\n'
    '          <div class="muted small" id="dl-status"></div>\n'
    '        </div>\n'
    '        <p class="muted small" id="dl-msg" hidden></p>\n'
        '      </div>\n'
    '    </div>\n'
    '  </section>\n'
)

# Вкладка «Замеры» (Benchmark): прогоны manage.sh test / длинный decode, история
# в localStorage, статистика движка — из panel-data.js (см. scripts/benchmark.js).
BENCH_NAV = (
    '\n    <button class="st-tab" role="tab" id="tab-btn-benchmark" aria-controls="view-benchmark" '
    'aria-selected="false" data-tab="benchmark">\n'
    '      <svg class="st-icon st-icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="13" r="8"/>'
    '<path d="M12 9.5V13l2.5 2.5M9 2h6"/></svg>\n'
    '      <span data-i18n="tab.benchmark">Benchmark</span></button>'
)

BENCH_SECTION = (
    '\n  <!-- ============================ Benchmark (restrata) ============================ -->\n'
    '  <section class="view view--benchmark" id="view-benchmark" role="tabpanel" '
    'aria-labelledby="tab-btn-benchmark" hidden>\n'
    '    <div class="about">\n'
    '      <div class="st-card">\n'
    '        <div class="req-head"><span class="card-title" data-i18n="bench.title">Benchmark</span></div>\n'
    '        <p class="muted small" data-i18n="bench.hint">Short — warmup + measurement like '
    './manage.sh test. Long — 1500-token decode (comparison baseline).</p>\n'
    '        <div class="m-actions">\n'
    '          <button class="st-btn" id="bench-short" type="button" data-i18n="bench.short">Short + warmup</button>\n'
    '          <button class="st-btn st-btn--primary" id="bench-long" type="button" data-i18n="bench.long">Long 1500</button>\n'
    '          <button class="st-btn" id="bench-copy" type="button" data-i18n="bench.copy">Copy result</button>\n'
    '          <button class="st-btn" id="bench-clear" type="button" data-i18n="bench.clear">Clear</button>\n'
    '        </div>\n'
    '        <p class="muted small" id="bench-status" hidden></p>\n'
    '        <div class="dl-table-wrap">\n'
    '        <table class="bench-t" id="bench-t" hidden>\n'
    '          <thead><tr><th>Time</th><th>Test</th><th>Sec</th><th>Tok</th><th>Eff t/s</th>'
    '<th>Engine t/s</th><th>Hit %</th><th>Evict</th></tr></thead>\n'
    '          <tbody id="bench-rows"></tbody>\n'
    '        </table>\n'
    '        </div>\n'
    '        <p class="muted small" id="bench-empty" data-i18n="bench.empty">No runs yet.</p>\n'
    '      </div>\n'
    '    </div>\n'
    '  </section>\n'
)

# Отдельная диагностика качества: вставляется и в уже созданный web-native.
BENCH_QUALITY = (
    '        <div class="st-card" id="bench-quality-card">\n'
    '          <h3 id="bench-quality-title">Model diagnostic</h3>\n'
    '          <p class="muted small" id="bench-quality-hint"></p>\n'
    '          <button class="st-btn" id="bench-quality" type="button">Run diagnostic</button> '
    '          <button class="st-btn" id="bench-quality-copy" type="button" disabled>Copy report</button>\n'
    '          <button class="st-btn" id="bench-quality-stop" type="button" disabled>Остановить</button>\n'
    '          <p class="muted small" id="bench-quality-status" aria-live="polite"></p>\n'
    '          <textarea id="bench-quality-report" readonly rows="14" style="width:100%;box-sizing:border-box" '
    'aria-label="Diagnostic report"></textarea>\n'
    '        </div>\n'
)

BENCH_ALL = (
    '        <div class="st-card" id="bench-all-card">\n'
    '          <h3>Полная диагностика</h3>\n'
    '          <p class="muted small">Синтетические GPU-тесты; API проверяется только если Nemotron уже загружена. '
    'Нагружает GPU и может замедлить работающую модель. Временный разреженный файл имеет логический размер 18,9 ГБ. '
    'Без выгрузки модели; неподдержанные проверки отмечаются SKIP.</p>\n'
    '          <button class="st-btn st-btn--primary" id="bench-all" type="button">Запустить все проверки</button> '
    '          <button class="st-btn" id="bench-all-stop" type="button" disabled>Остановить</button> '
    '          <button class="st-btn" id="bench-all-copy" type="button" disabled>Копировать отчёт</button>\n'
    '          <p class="muted small" id="bench-all-status" aria-live="polite"></p>\n'
    '          <textarea id="bench-all-report" readonly rows="18" style="width:100%;box-sizing:border-box" aria-label="Полный отчёт"></textarea>\n'
    '        </div>\n'
)

BENCH_INTELLIGENCE = (
    '        <div class="st-card" id="bench-intelligence-card">\n'
    '          <h3>Мини-тест рассуждения</h3>\n'
    '          <p class="muted small">4 короткие задачи. Совпадения — не IQ и не общая оценка модели.</p>\n'
    '          <button class="st-btn" id="bench-intelligence" type="button">Проверить рассуждение</button> '
    '          <button class="st-btn" id="bench-intelligence-stop" type="button" disabled>Остановить</button> '
    '          <button class="st-btn" id="bench-intelligence-copy" type="button" disabled>Копировать отчёт</button>\n'
    '          <p class="muted small" id="bench-intelligence-status" aria-live="polite"></p>\n'
    '          <textarea id="bench-intelligence-report" readonly rows="12" style="width:100%;box-sizing:border-box" aria-label="Отчёт теста рассуждения"></textarea>\n'
    '        </div>\n'
)

# restrata-i18n.js — overlay для родного веба: перевод help-строк GET /config до рендера формы.
# доливаем статические надписи (cards/facts/settings) поверх базовых ключей
for _lang, _d in STATIC_OVERLAY.items():
    LOCALE_OVERLAY.setdefault(_lang, {}).update(_d)
# карточка скачивания dl.* + пере-перевод cfg-сообщений (MODELS_OVERLAY)
for _lang, _d in MODELS_OVERLAY.items():
    LOCALE_OVERLAY.setdefault(_lang, {}).update(_d)
# вкладка «Замеры» (Benchmark, scripts/benchmark.js)
for _lang, _d in BENCH_OVERLAY.items():
    LOCALE_OVERLAY.setdefault(_lang, {}).update(_d)

RESTRATA_I18N_JS = r"""/* restrata-i18n (generated by scripts/patch-native-web.py — do not edit)
 * Overlay поверх родной локализации: GET /config отдаёт технические help-строки —
 * до рендера формы они заменяются человекочитаемыми подписями на языке интерфейса
 * (10 языков, порядок = EDITABLE в serve/runconfig.py). Скрипт загружается до app.js. */
(function () {
  "use strict";
  var KEYS = __KEYS__;
  var CFG_HELP = __CFG_HELP__;
  function lang() {
    try { if (window.StrataI18n && window.StrataI18n.lang) return window.StrataI18n.lang; } catch (e) {}
    try { return JSON.parse(localStorage.getItem("strata.lang") || '"en"') || "en"; } catch (e) { return "en"; }
  }
  function cfgHelp(key, fallback) {
    var m = CFG_HELP[lang()] || CFG_HELP.en;
    var i = KEYS.indexOf(key);
    return i >= 0 && m[i] ? m[i] : fallback;
  }
  var CFG_ORIG = {};                       // ключ -> исходная help-строка сервера
  function tr(key, en, vars) {
    try { if (window.StrataI18n && window.StrataI18n.tr) return window.StrataI18n.tr(key, en, vars); } catch (e) {}
    return en;
  }
  /* пере-перевод УЖЕ отрендеренной формы настроек: app.js строит её один раз,
     при смене языка подписи/подсказки/default/on/off должны переезжать на новый язык */
  function retranslateCfg() {
    var form = document.getElementById("cfg-form");
    if (!form) return;
    Array.prototype.forEach.call(form.querySelectorAll("label"), function (lb) {
      var code = lb.querySelector("code");
      if (!code) return;
      var key = (code.textContent || "").trim();
      var text = cfgHelp(key, CFG_ORIG[key] != null ? CFG_ORIG[key] : null);
      if (!text) return;
      for (var n = lb.firstChild; n; n = n.nextSibling) {
        if (n.nodeType === 3 && n.textContent.trim()) { n.textContent = text; break; }
      }
      lb.setAttribute("title", text);
    });
    var def = tr("cfg.default", "default");
    Array.prototype.forEach.call(form.querySelectorAll('option[value=""]'), function (o) { o.textContent = def; });
    Array.prototype.forEach.call(form.querySelectorAll('option[value="true"]'), function (o) { o.textContent = tr("cfg.on", "on"); });
    Array.prototype.forEach.call(form.querySelectorAll('option[value="false"]'), function (o) { o.textContent = tr("cfg.off", "off"); });
    Array.prototype.forEach.call(form.querySelectorAll('input[placeholder]'), function (i) {
      if (i.getAttribute("placeholder") === "default" || i.dataset.rtrDef === "1") {
        i.dataset.rtrDef = "1";                // помечаем наш плейсхолдер, чтобы пере-переводить и обратно
        i.setAttribute("placeholder", def);
      }
    });
  }
  var orig = window.fetch && window.fetch.bind(window);
  if (!orig) return;
  window.fetch = function (input, init) {
    var url = typeof input === "string" ? input : (input && input.url) || "";
    var method = (init && init.method) || (input && input.method) || "GET";
    var p = orig(input, init);
    if (method === "GET" && /(^|\/)config(\?|$)/.test(url.replace(/^\.?\//, ""))) {
      return p.then(function (r) {
        if (!r.ok) return r;
        return r.clone().json().then(function (j) {
          try { if (j && Array.isArray(j.keys)) j.keys.forEach(function (k) {
            if (!(k.key in CFG_ORIG)) CFG_ORIG[k.key] = k.help;
            k.help = cfgHelp(k.key, k.help);
          }); } catch (e) {}
          return new Response(JSON.stringify(j), { status: r.status, statusText: r.statusText,
            headers: { "Content-Type": "application/json" } });
        }).catch(function () { return r; });
      });
    }
    return p;
  };
  /* смена языка: после setLanguage (каталог догрузился) пере-переводим форму */
  try {
    var api = window.StrataI18n;
    if (api && api.setLanguage && !api.__rtr) {
      var origSet = api.setLanguage.bind(api);
      api.setLanguage = function (code) {
        return Promise.resolve(origSet(code)).then(function (r) { setTimeout(retranslateCfg, 30); return r; });
      };
      api.__rtr = true;
    }
  } catch (e) {}
  if (typeof document === "undefined") return;
  document.addEventListener("change", function (ev) {
    if (ev.target && (ev.target.id === "lang" || (ev.target.closest && ev.target.closest("#cfg-form")))) setTimeout(retranslateCfg, 60);
  }, true);
  /* app.js перерисовывает форму после сохранения — переводим заново */
  try {
    var f0 = document.getElementById("cfg-form");
    if (f0 && !f0.__rtrObs) {
      var obs = new MutationObserver(function () { setTimeout(retranslateCfg, 10); });
      obs.observe(f0, { childList: true });
      f0.__rtrObs = obs;
    }
  } catch (e) {}
  document.addEventListener("DOMContentLoaded", function () { setTimeout(retranslateCfg, 120); });
})();
"""



def _step(done: list[str], label: str) -> bool:
    done.append(label)
    return True


def _skip(done: list[str], label: str) -> bool:
    print(f"[web-patch] пропущено: {label} (якорь не найден — изменился апстрим?)", file=sys.stderr)
    return False


def patch_index(html: str, done: list[str]) -> str:
    # --- брендинг: заголовок страницы ---
    if f"<title>{BRAND}</title>" in html:
        pass
    elif "<title>PolyStrata</title>" in html:
        html = html.replace("<title>PolyStrata</title>", f"<title>{BRAND}</title>", 1)
        _step(done, "index.html: заголовок страницы -> ReStrata")
    else:
        _skip(done, "заголовок страницы")
    # --- брендинг: логотип-ссылка в шапке -> просто название ---
    if '<span class="st-header__brand">' in html:
        pass
    else:
        html, n = re.subn(r'<a class="st-header__brand"[^>]*>.*?</a>',
                          f'<span class="st-header__brand">{BRAND}</span>', html, count=1, flags=re.S)
        if n:
            _step(done, "index.html: логотип без внешней ссылки")
        else:
            _skip(done, "логотип шапки")
    # --- вкладка Requests: ключ локали ---
    if 'data-i18n="tab.requests"' not in html and "<span>Requests</span>" in html:
        html = html.replace("<span>Requests</span>", '<span data-i18n="tab.requests">Requests</span>', 1)
        _step(done, "index.html: вкладке Requests добавлен ключ i18n")
    # --- вкладка Запросы: встроенный API-монитор вместо карточки-ссылки ---
    if 'id="am-root"' in html:
        pass
    else:
        html, n = re.subn(
            r'(<section class="view view--requests"[^>]*>).*(</section>\s*\n\s*<!-- ============================ Experts)',
            r"\g<1>" + REQUESTS_VIEW_NEW.replace("\\", "\\") + r"\g<2>",
            html, count=1, flags=re.S)
        if n:
            _step(done, "index.html: API-монитор встроен во вкладку Requests")
        else:
            _skip(done, "встраивание API-монитора")
    # --- Settings: перенос карточек из About в отдельную вкладку ---
    if 'id="view-settings"' not in html:
        s_anchor = html.find('<span class="card-title">Settings</span>')
        cfg_start = html.find('<div class="st-card cfg-card"', s_anchor if s_anchor > 0 else 0)
        tail_anchor = html.find("\n    </div>\n  </section>\n</main>", cfg_start if cfg_start > 0 else 0)
        if s_anchor > 0 and cfg_start > s_anchor and tail_anchor > cfg_start:
            s_start = html.rfind('<div class="st-card">', 0, s_anchor)
            settings_block = html[s_start:cfg_start]
            cfg_block = html[cfg_start:tail_anchor]
            # из перенесённой карточки выбрасываем ссылку на репозиторий оригинала
            settings_block = re.sub(r'<a href="https://github\.com/[^"]*PolyStrata"[^>]*>.*?</a>\s*',
                                    "", settings_block, flags=re.S)
            settings_section = (
                '\n  <!-- ============================ Settings (restrata: перенесено из About) ============================ -->\n'
                '  <section class="view view--settings" id="view-settings" role="tabpanel" aria-labelledby="tab-btn-settings" hidden>\n'
                '    <div class="about">\n'
                f"{settings_block}{cfg_block}    </div>\n  </section>\n"
            )
            about_comment = html.find("  <!-- ============================ About")
            if about_comment > 0:
                # вырезаем карточки из About и вставляем благодарность в конец
                html = html[:s_start] + THANKS_CARD + html[tail_anchor:]
                html = html[:about_comment] + settings_section + html[about_comment:]
                _step(done, "index.html: вкладка Settings (перенос из About) + благодарность")
            else:
                _skip(done, "вкладка Settings (не найдена секция About)")
        else:
            _skip(done, "вкладка Settings (карточки не найдены)")
    # --- вкладка Models: секция перед About (кнопка добавляется после кнопки Settings ниже) ---
    if 'id="view-models"' not in html:
        about_c = html.find("  <!-- ============================ About")
        if about_c > 0:
            html = html[:about_c] + MODELS_SECTION + html[about_c:]
            _step(done, "index.html: секция вкладки Models")
        else:
            _skip(done, "вкладка Models (секция: не найден якорь About)")
    # --- вкладка Benchmark: секция перед About (кнопка добавляется ниже, после Models) ---
    if 'id="view-benchmark"' not in html:
        about_c = html.find("  <!-- ============================ About")
        if about_c > 0:
            html = html[:about_c] + BENCH_SECTION + html[about_c:]
            _step(done, "index.html: секция вкладки Benchmark")
        else:
            _skip(done, "вкладка Benchmark (секция: не найден якорь About)")
    # Обновляем также ранее извлечённый web-native, не только новую секцию.
    if 'id="view-benchmark"' in html and 'id="bench-quality-card"' not in html:
        anchor = '        <p class="muted small" id="bench-status" hidden></p>'
        if anchor in html:
            html = html.replace(anchor, BENCH_QUALITY + anchor, 1)
            _step(done, "index.html: диагностика модели в Benchmark")
        else:
            _skip(done, "диагностика модели (не найден bench-status)")
    if 'id="view-benchmark"' in html and 'id="bench-all-card"' not in html:
        anchor = '        <p class="muted small" id="bench-status" hidden></p>'
        if anchor in html:
            html = html.replace(anchor, BENCH_ALL + anchor, 1)
            _step(done, "index.html: полная диагностика в Benchmark")
        else:
            _skip(done, "полная диагностика (не найден bench-status)")
    # установки после PR #38: карточка скачивания была скрыта до успешного
    # опроса — показываем её всегда (сообщение о недоступности — в dl-msg)
    if 'id="dl-card" hidden' in html:
        html = html.replace('id="dl-card" hidden', 'id="dl-card"')
        _step(done, "index.html: dl-card показана всегда")
    # --- data-i18n для статических надписей, которые апстрим не разметил ---
    MARKS = [
        ('<span>Experts</span>', '<span data-i18n="tab.experts">Experts</span>'),
        ('<span class="card-title">Model and engine</span>',
         '<span class="card-title" data-i18n="about.model">Model and engine</span>'),
        ('<span class="card-title">This PC</span>',
         '<span class="card-title" data-i18n="about.pc">This PC</span>'),
        ('<span class="card-title">Connect your tools</span>',
         '<span class="card-title" data-i18n="about.tools">Connect your tools</span>'),
        ('<p class="muted">Any OpenAI- or Anthropic-compatible client works with these addresses.</p>',
         '<p class="muted" data-i18n="about.tools.hint">Any OpenAI- or Anthropic-compatible client works with these addresses.</p>'),
        ('<span class="card-title">Settings</span>',
         '<span class="card-title" data-i18n="settings.card">Settings</span>'),
        ('>API key <output>only if the server was started with one</output></label>',
         '><span data-i18n="settings.apikey">API key</span> <output data-i18n="settings.apikey.hint">only if the server was started with one</output></label>'),
        ('placeholder="Not needed"',
         'placeholder="Not needed" data-i18n-placeholder="settings.apikey.placeholder"'),
        ('<div class="toggle-row"><span>Dark theme</span>',
         '<div class="toggle-row"><span data-i18n="settings.dark">Dark theme</span>'),
        ('aria-label="Dark theme"', 'aria-label="Dark theme" data-i18n-label="settings.dark"'),
        ('<p class="muted small">Settings and the key are kept in this browser only.',
         '<p class="muted small" data-i18n="settings.note">Settings and the key are kept in this browser only.'),
        ('<span class="card-title">Model settings</span>',
         '<span class="card-title" data-i18n="cfg.title">Model settings</span>'),
        ('<p class="muted small">Kept in the model\'s run config',
         '<p class="muted small" data-i18n="cfg.hint">Kept in the model\'s run config'),
        ('id="cfg-save" type="button">Save</button>',
         'id="cfg-save" type="button" data-i18n="cfg.save">Save</button>'),
    ]
    for find_s, repl_s in MARKS:
        if repl_s in html:
            continue                          # уже размечено (повторный web-patch)
        if find_s not in html:
            _skip(done, "data-i18n: " + find_s[:50])
            continue
        html = html.replace(find_s, repl_s, 1)
        _step(done, "data-i18n: " + repl_s.split('"')[1] if '"' in repl_s else "data-i18n")
    # --- оставшиеся упоминания бренда в текстах (напр. "close PolyStrata's window") ---
    if "PolyStrata's" in html:
        html = html.replace("PolyStrata's", f"{BRAND}'s")
        _step(done, "index.html: упоминания PolyStrata's -> ReStrata's")
    # --- стиль для скролла новой вкладки + скрытие мёртвых вкладок Images/Experts ---
    if RESTATA_CSS not in html and "</head>" in html:
        html = html.replace("</head>", RESTATA_CSS + "</head>", 1)
        _step(done, "index.html: restrata-css (скролл Настроек, скрытие Images/Experts)")
    # Keep the upstream tab element for app.js, but hide its navigation button.
    # Separate style id also migrates installations patched with older CSS.
    trace_css = '<style id="restrata-hide-ttrace">.st-tab[data-tab="ttrace"]{display:none!important}</style>'
    if 'id="restrata-hide-ttrace"' not in html and "</head>" in html:
        html = html.replace("</head>", trace_css + "</head>", 1)
        _step(done, "index.html: скрыта кнопка TTRACE")
    # --- кнопка вкладки Settings в навигации ---
    if 'data-tab="settings"' not in html:
        anchor = html.find('<button class="st-tab" role="tab" id="tab-btn-about"')
        if anchor > 0:
            html = html[:anchor] + SETTINGS_TAB + "\n    " + html[anchor:]
            _step(done, "index.html: кнопка вкладки Settings")
        else:
            _skip(done, "кнопка вкладки Settings")
    # --- кнопка вкладки Models: сразу после кнопки Settings (или после About) ---
    if 'id="tab-btn-models"' not in html:
        s_btn = html.find('<span data-i18n="tab.settings">Settings</span></button>')
        if s_btn > 0:
            s_end = s_btn + len('<span data-i18n="tab.settings">Settings</span></button>')
            html = html[:s_end] + MODELS_NAV + html[s_end:]
            _step(done, "index.html: кнопка вкладки Models")
        else:
            a_btn = html.find('<button class="st-tab" role="tab" id="tab-btn-about"')
            if a_btn > 0:
                html = html[:a_btn] + MODELS_NAV + "\n    " + html[a_btn:]
                _step(done, "index.html: кнопка вкладки Models (перед About)")
            else:
                _skip(done, "кнопка вкладки Models")
    # Migrate an existing patched page without duplicating the new card.
    if 'id="view-benchmark"' in html and 'id="bench-intelligence-card"' not in html:
        anchor = '        <p class="muted small" id="bench-status" hidden></p>'
        if anchor in html:
            html = html.replace(anchor, BENCH_INTELLIGENCE + anchor, 1)
            _step(done, "index.html: мини-тест рассуждения")
    # Older pages already have the diagnostic card; add the stop control in place.
    if 'id="bench-quality-card"' in html and 'id="bench-quality-stop"' not in html:
        anchor = '          <p class="muted small" id="bench-quality-status" aria-live="polite"></p>'
        if anchor in html:
            html = html.replace(anchor, '          <button class="st-btn" id="bench-quality-stop" type="button" disabled>Остановить</button>\n' + anchor, 1)

    # --- кнопка вкладки Benchmark: сразу после кнопки Models (запасные якоря ниже) ---
    if 'id="tab-btn-benchmark"' not in html:
        m_btn = html.find('<span data-i18n="tab.models">Models</span></button>')
        if m_btn > 0:
            m_end = m_btn + len('<span data-i18n="tab.models">Models</span></button>')
            html = html[:m_end] + BENCH_NAV + html[m_end:]
            _step(done, "index.html: кнопка вкладки Benchmark")
        else:
            s_btn2 = html.find('<span data-i18n="tab.settings">Settings</span></button>')
            if s_btn2 > 0:
                s_end2 = s_btn2 + len('<span data-i18n="tab.settings">Settings</span></button>')
                html = html[:s_end2] + BENCH_NAV + html[s_end2:]
                _step(done, "index.html: кнопка вкладки Benchmark (после Settings)")
            else:
                _skip(done, "кнопка вкладки Benchmark")
    return html


def patch_locales(web: pathlib.Path, done: list[str]) -> None:
    loc = web / "locales"
    if not loc.is_dir():
        _skip(done, "локали (каталога locales нет)")
        return
    for f in sorted(loc.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _skip(done, f"локаль {f.name} (не JSON)")
            continue
        changed = []
        ru = f.name.lower().startswith("ru")

        # замена строк делается простым проходом по плоскому виду ключей
        flat: dict = {}

        def flatten(node, prefix=""):
            if isinstance(node, dict):
                for k, v in node.items():
                    flatten(v, f"{prefix}.{k}" if prefix else k)
            else:
                flat[prefix] = node

        flatten(data)
        for k in [k for k in flat if k == "header.github" or k.startswith("header.github.")]:
            del flat[k]
            changed.append("-header.github")
        for k, v in list(flat.items()):
            if isinstance(v, str) and "PolyStrata" in v:
                flat[k] = v.replace("PolyStrata", BRAND)
                changed.append("~PolyStrata")
        ov = LOCALE_OVERLAY.get(f.stem.lower(), None)
        for key in list(LOCALE_DEFAULTS) + (list(ov.keys()) if ov else []):
            if key in flat:
                continue
            if ov and key in ov:
                flat[key] = ov[key]
            elif key in LOCALE_DEFAULTS:
                ru_v, other_v = LOCALE_DEFAULTS[key]
                flat[key] = ru_v if ru else other_v
            else:
                continue
            changed.append(f"+{key}")
        # формат каталога — ПЛОСКИЙ {"key": "text"}: i18n.js делает catalog[key],
        # вложенный JSON не работает (всё молча падает в английский фоллбек)
        if changed:
            f.write_text(json.dumps(flat, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            _step(done, f"локаль {f.name}: {', '.join(sorted(set(changed)))}")


# app.js: hardcoded EN labels of the About facts (renderAbout) → tr() с ключами каталога.
# Якоря точные по апстриму 42e489d; при несовпадении шаг просто пропускается (_skip).
APPJS_TR = [
    ('["Model", eng.model],', '[tr("facts.model", "Model"), eng.model],'),
    ('["Engine", eng.version', '[tr("facts.engine", "Engine"), eng.version'),
    ('"built from source"', 'tr("facts.engine.source", "built from source")'),
    ('["Context", eng.max_context', '[tr("facts.context", "Context"), eng.max_context'),
    ('["KV cache", kv ?', '[tr("facts.kv", "KV cache"), kv ?'),
    ('["Experts in VRAM", eng.expert_slots', '[tr("facts.experts", "Experts in VRAM"), eng.expert_slots'),
    ('["Speculation", eng.spec', '[tr("facts.spec", "Speculation"), eng.spec'),
    ('["Images", eng.images ? "on" : "off"],', '[tr("facts.images", "Images"), eng.images ? tr("facts.on", "on") : tr("facts.off", "off")],'),
    ('["Experimental speed projection", projectionText(eng.cvec)],', '[tr("facts.cvec", "Experimental speed projection"), projectionText(eng.cvec)],'),
    ('["GPU", st.gpu_name', '[tr("facts.gpu", "GPU"), st.gpu_name'),
    ('["CPU", st.cpu_name', '[tr("facts.cpu", "CPU"), st.cpu_name'),
    ('["RAM", hw.ram_total', '[tr("facts.ram", "RAM"), hw.ram_total'),
    ('["Server", st.server_ip || null],', '[tr("facts.server", "Server"), st.server_ip || null],'),
    ('["OpenAI base URL", `${base}/v1`, true],', '[tr("facts.openai", "OpenAI base URL"), `${base}/v1`, true],'),
    ('["Anthropic base URL", base, true],', '[tr("facts.anthropic", "Anthropic base URL"), base, true],'),
    ('["Model name", eng.model, true],', '[tr("facts.modelname", "Model name"), eng.model, true],'),
    # форма настроек грузилась только при открытии About: карточка переехала в
    # отдельную вкладку Settings — на неё (и на Models) триггер тоже нужен
    ('if (tab === "about") loadConfig();',
     'if (tab === "about" || tab === "settings" || tab === "models") loadConfig();'),
    # сообщения карточки Model settings + подписи on/off
    ('const opts = k.kind === "bool" ? [["true", "on"], ["false", "off"]]',
     'const opts = k.kind === "bool" ? [["true", tr("cfg.on", "on")], ["false", tr("cfg.off", "off")]]'),
    ('$("cfg-msg").textContent = "Nothing changed."; return;',
     '$("cfg-msg").textContent = tr("cfg.nothing", "Nothing changed."); return;'),
    ('? `Saved (${b.changed.join(", ")}); the earlier file is ${b.file}.bak. Start the model again to use it.` : "Nothing changed.";',
     '? tr("cfg.saved", "Saved ({keys}); the earlier file is {file}.bak — start the model again to use it.", {keys: b.changed.join(", "), file: b.file}) : tr("cfg.nothing", "Nothing changed.");'),
    ('toast("error", "Not saved", String(e.message || e), 6000);',
     'toast("error", tr("cfg.notsaved", "Not saved"), String(e.message || e), 6000);'),
]


# Keep model IDs in option values; shorten only the label visible in the header.
HEADER_MODEL_FUNCTION = r'''function restrataHeaderModelName(m) {
  const text = [m.path, m.id, m.display_name].filter(Boolean).join(" ").toLowerCase();
  if (text.includes("flint")) return "Flint 1.1";
  if (text.includes("granite")) return "Granite 4";
  if (text.includes("medgemma")) return "MedGemma 2";
  if (text.includes("gemma")) return "Gemma 4";
  if (text.includes("inkling")) return "Inkling 2 Mini";
  if (text.includes("leanqwen")) return "LeanQwen (Qwen4)";
  if (text.includes("ornith")) return "Ornith";
  if (text.includes("pplx") || text.includes("qwen38") || text.includes("qwen-3-8") || text.includes("qwen3.8")) return "PPLX";
  return m.display_name || m.id || "";
}
async function loadModels() {'''

def patch_app_js(web_dir: pathlib.Path, done: list[str]) -> None:
    app = web_dir / "app.js"
    if not app.is_file():
        _skip(done, "app.js (файла нет)")
        return
    src = app.read_text(encoding="utf-8")
    n = 0
    header_anchor = "async function loadModels() {"
    if "function restrataHeaderModelName(m) {" not in src:
        if header_anchor in src:
            src = src.replace(header_anchor, HEADER_MODEL_FUNCTION, 1)
            n += 1
        else:
            _skip(done, "app.js: заголовок моделей не найден")
    old_label = '${esc(m.display_name && m.display_name !== m.id ? `${m.display_name} (${m.id})` : m.id)}'
    new_label = '${esc(restrataHeaderModelName(m))}'
    if new_label not in src:
        if old_label in src and "function restrataHeaderModelName(m) {" in src:
            src = src.replace(old_label, new_label, 1)
            n += 1
        else:
            _skip(done, "app.js: название модели в заголовке не найдено")
    for find_s, repl_s in APPJS_TR:
        if repl_s in src:
            continue                                  # уже пропатчено
        if find_s not in src:
            _skip(done, "app.js: " + find_s[:44])
            continue
        src = src.replace(find_s, repl_s, 1)
        n += 1
    if n:
        app.write_text(src, encoding="utf-8")
        done.append(f"app.js: локализация и названия моделей ({n})")


def patch(web_dir: pathlib.Path, repo_root: pathlib.Path) -> list[str]:
    done: list[str] = []
    index = web_dir / "index.html"
    if not index.is_file():
        raise SystemExit(f"{index} не найден — сначала извлеките serve/web из образа (manage.sh web-patch)")
    html = index.read_text(encoding="utf-8")
    html = patch_index(html, done)
    index.write_text(html, encoding="utf-8")
    fav = web_dir / "favicon-restrata.svg"
    if not fav.is_file() or fav.read_text(encoding="utf-8") != FAVICON_SVG:
        fav.write_text(FAVICON_SVG, encoding="utf-8")
        done.append("favicon-restrata.svg создан")
    if 'href="web/favicon.svg"' in html:
        index.write_text(html.replace('href="web/favicon.svg"', 'href="web/favicon-restrata.svg"', 1), encoding="utf-8")
        done.append("index.html: фавикон -> ReStrata")
    patch_locales(web_dir, done)
    # restrata-i18n.js: overlay /config (человекочитаемые подписи параметров на языке интерфейса)
    i18n_js = RESTRATA_I18N_JS.replace("__KEYS__", json.dumps(KEYS, ensure_ascii=False))
    i18n_js = i18n_js.replace("__CFG_HELP__", json.dumps(CFG_HELP, ensure_ascii=False, indent=1))
    r18 = web_dir / "restrata-i18n.js"
    if not r18.is_file() or r18.read_text(encoding="utf-8") != i18n_js:
        r18.write_text(i18n_js, encoding="utf-8")
        done.append("restrata-i18n.js создан")
    tag_i18n = '<script src="web/restrata-i18n.js"></script>'
    if tag_i18n not in html:
        anchor = html.find('<script src="web/app.js"')
        if anchor > 0:
            html = html[:anchor] + tag_i18n + "\n    " + html[anchor:]
            done.append("index.html: restrata-i18n.js до app.js")
        elif "</body>" in html:
            html = html.replace("</body>", tag_i18n + "\n</body>", 1)
            done.append("index.html: restrata-i18n.js перед </body>")
    index.write_text(html, encoding="utf-8")
    patch_app_js(web_dir, done)
    for name in ("panel.js", "apimon.js", "restrata-models.js", "model-diagnostics.js", "benchmark.js"):
        src = repo_root / "scripts" / name
        dst = web_dir / name
        if src.is_file() and (not dst.is_file() or dst.read_text(encoding="utf-8") != src.read_text(encoding="utf-8")):
            shutil.copyfile(src, dst)
            done.append(f"{name} обновлён")
    for name in ("panel.js", "apimon.js", "restrata-models.js", "model-diagnostics.js", "benchmark.js"):
        tag = f'<script src="web/{name}"></script>'
        if tag not in html and "</body>" in html:
            html = index.read_text(encoding="utf-8")
            html = html.replace("</body>", f"{tag}</body>")
            index.write_text(html, encoding="utf-8")
            done.append(f"index.html: добавлен тег {name}")
    # Existing patched pages may already have benchmark.js: insert its dependency before it.
    html = index.read_text(encoding="utf-8")
    diag_tag = '<script src="web/model-diagnostics.js"></script>'
    bench_tag = '<script src="web/benchmark.js"></script>'
    if diag_tag in html and bench_tag in html and html.index(diag_tag) > html.index(bench_tag):
        html = html.replace(diag_tag, "", 1).replace(bench_tag, diag_tag + "\n" + bench_tag, 1)
        index.write_text(html, encoding="utf-8")
    pd = web_dir / "panel-data.js"
    if not pd.is_file():
        pd.write_text("window.PANEL_DATA = null;\n", encoding="utf-8")
        done.append("panel-data.js создан (пустой)")
    return done


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    web = pathlib.Path(sys.argv[1]).resolve()
    root = pathlib.Path(__file__).resolve().parent.parent
    for line in patch(web, root):
        print(f"[web-patch] {line}")
