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

THANKS_CARD = (
    '\n      <div class="st-card">\n'
    '        <span class="card-title">Благодарность</span>\n'
    '        <p class="muted small">ReStrata построен на движке и вебе '
    f'<a href="{UPSTREAM_URL}" target="_blank" rel="noopener noreferrer">PolyStrata</a> '
    'от simplexai-labs — спасибо за отличную работу. Эта сборка адаптирована под gfx906 '
    'и дополнена панелью мониторинга (вкладка «Монитор»).</p>\n'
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
RESTATA_CSS = ('<style id="restrata-css">#view-settings{overflow-y:auto}'
               '.st-tab[data-tab="images"],.st-tab[data-tab="experts"]{display:none!important}</style>\n')

FAVICON_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
               '<rect width="32" height="32" rx="7" fill="#101614"/>'
               '<path fill="#10b981" fill-rule="evenodd" '
               'd="M10 7h7.5a5.5 5.5 0 0 1 2.9 10.2L24 25h-4.6l-3-6.5H13.5V25H10V7zm3.5 3.4v4.8h3.8'
               'a2.4 2.4 0 1 0 0-4.8h-3.8z"/></svg>\n')

LOCALE_DEFAULTS = {  # ключ -> (значение для ru-локали, значение для остальных)
    "tab.settings": ("Настройки", "Settings"),
    "tab.requests": ("Запросы", "Requests"),
    "tab.about": ("О программе", "About"),
}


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
            r"\g<1>" + REQUESTS_VIEW_NEW.replace("\\", "\\\\") + r"\g<2>",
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
    # --- оставшиеся упоминания бренда в текстах (напр. "close PolyStrata's window") ---
    if "PolyStrata's" in html:
        html = html.replace("PolyStrata's", f"{BRAND}'s")
        _step(done, "index.html: упоминания PolyStrata's -> ReStrata's")
    # --- стиль для скролла новой вкладки + скрытие мёртвых вкладок Images/Experts ---
    if RESTATA_CSS not in html and "</head>" in html:
        html = html.replace("</head>", RESTATA_CSS + "</head>", 1)
        _step(done, "index.html: restrata-css (скролл Настроек, скрытие Images/Experts)")
    # --- кнопка вкладки Settings в навигации ---
    if 'data-tab="settings"' not in html:
        anchor = html.find('<button class="st-tab" role="tab" id="tab-btn-about"')
        if anchor > 0:
            html = html[:anchor] + SETTINGS_TAB + "\n    " + html[anchor:]
            _step(done, "index.html: кнопка вкладки Settings")
        else:
            _skip(done, "кнопка вкладки Settings")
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
        for key, (ru_v, other_v) in LOCALE_DEFAULTS.items():
            if key not in flat:
                flat[key] = ru_v if ru else other_v
                changed.append(f"+{key}")
        # собираем обратно вложенный dict
        out: dict = {}
        for k, v in sorted(flat.items()):
            node = out
            parts = k.split(".")
            for p in parts[:-1]:
                node = node.setdefault(p, {})
            node[parts[-1]] = v
        if changed:
            f.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            _step(done, f"локаль {f.name}: {', '.join(sorted(set(changed)))}")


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
    for name in ("panel.js", "apimon.js"):
        src = repo_root / "scripts" / name
        dst = web_dir / name
        if src.is_file() and (not dst.is_file() or dst.read_text(encoding="utf-8") != src.read_text(encoding="utf-8")):
            shutil.copyfile(src, dst)
            done.append(f"{name} обновлён")
    for name in ("panel.js", "apimon.js"):
        tag = f'<script src="web/{name}"></script>'
        if tag not in html and "</body>" in html:
            html = index.read_text(encoding="utf-8")
            html = html.replace("</body>", f"{tag}</body>")
            index.write_text(html, encoding="utf-8")
            done.append(f"index.html: добавлен тег {name}")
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
