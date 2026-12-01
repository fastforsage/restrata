#!/usr/bin/env python3
"""Готовит локальную копию родного веба PolyStrata (serve/web) к встраиванию панели.

Вызывается из manage.sh (web-patch и автоматически в start/restart):
  1) manage.sh извлекает serve/web из образа в ./web-native/ (docker create + cp),
     если её ещё нет или образ обновился (метка .image-id);
  2) этот скрипт делает остальное, идемпотентно:
       * добавляет в index.html тег <script src="web/panel.js"> (один раз);
       * кладёт свежий panel.js из scripts/ репозитория;
       * пишет стартовый panel-data.js (window.PANEL_DATA = null), его дальше
         каждые 2 с перезаписывает metrics-writer.py в контейнере.

Запуск: python3 scripts/patch-native-web.py ./web-native
"""
from __future__ import annotations

import pathlib
import shutil
import sys

SCRIPT_TAG = '<script src="web/panel.js"></script>'


def patch(web_dir: pathlib.Path, repo_root: pathlib.Path) -> list[str]:
    done = []
    index = web_dir / "index.html"
    if not index.is_file():
        raise SystemExit(f"{index} не найден — сначала извлеките serve/web из образа (manage.sh web-patch)")
    html = index.read_text(encoding="utf-8")
    if SCRIPT_TAG not in html:
        if "</body>" not in html:
            raise SystemExit("index.html без </body> — неожиданная структура родного веба")
        html = html.replace("</body>", f"{SCRIPT_TAG}</body>")
        index.write_text(html, encoding="utf-8")
        done.append("index.html: добавлен тег panel.js")
    src = repo_root / "scripts" / "panel.js"
    dst = web_dir / "panel.js"
    if not dst.is_file() or dst.read_text(encoding="utf-8") != src.read_text(encoding="utf-8"):
        shutil.copyfile(src, dst)
        done.append("panel.js обновлён")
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
