#!/usr/bin/env python3
"""Строгая проверка compose-файлов репозитория.

PyYAML молча допускает дублирующиеся ключи (последний выигрывает), а docker compose
на них падает с 'mapping key already defined'. Этот валидатор считает дубликат
ОШИБКОЙ и дополнительно проверяет python-блоки `command:` (bootstrap'ы) через ast.

Запуск: python3 dev/check-compose.py docker-compose.run.yml docker-compose.ab-xxdoman.yml
"""
from __future__ import annotations

import ast
import sys

import yaml


class StrictLoader(yaml.SafeLoader):
    pass


def _no_dup(loader: StrictLoader, node, deep=False):
    mapping = {}
    for k_node, v_node in node.value:  # сырые ноды пар — line marks доступны
        key = loader.construct_object(k_node, deep=True)
        if key in mapping:
            raise ValueError(
                f"дублирующийся ключ {key!r} (строка {k_node.start_mark.line + 1})"
            )
        mapping[key] = loader.construct_object(v_node, deep=True)
    return mapping


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_dup)


def check(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        doc = yaml.load(f, Loader=StrictLoader)  # дубликат -> ValueError
    svcs = doc.get("services", {})
    problems = []
    for name, svc in svcs.items():
        # override-файлы (docker-compose.web.yml и т.п.) дополняют базовый сервис — image там не нужен
        override_only = "override" in path or path.endswith("web.yml")
        for required in ("image",):
            if required not in svc and not override_only:
                problems.append(f"{name}: нет {required}")
        cmd = svc.get("command")
        if isinstance(cmd, list) and cmd and isinstance(cmd[-1], str) and ".venv/bin/python" in cmd[0]:
            try:
                ast.parse(cmd[-1])  # inline-bootstrap должен быть валидным python
            except SyntaxError as e:
                problems.append(f"{name}: bootstrap python, строка {e.lineno}: {e.msg}")
    line = f"{path}: OK — services: {sorted(svcs)}"
    if problems:
        line += "\n  ПРОБЛЕМЫ: " + "; ".join(problems)
        raise SystemExit(line)
    return line


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    results = [check(p) for p in sys.argv[1:]]
    print("\n".join(results))
