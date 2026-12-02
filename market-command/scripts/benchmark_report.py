"""Сборка docs/benchmark.md из файлов оценки.

    python scripts/benchmark_report.py [--sources docs/benchmark_sources.json] [--out docs/benchmark.md] [--check]

Каждое число в отчёте берётся из файла-доказательства по объявленному пути и печатается рядом с именем файла.
Вручную отчёт не редактируется: правится список источников, затем отчёт пересобирается. С флагом --check сценарий
ничего не пишет и возвращает 1, если сохранённый отчёт не совпадает с пересобранным (число в отчёте разошлось
с файлом оценки).

Формат списка источников:
  {"title": "...", "intro": ["абзац", ...],
   "sections": [{"title": "...", "status": "независимая оценка | самооценка автора | применение, не проверка | ...",
                 "note": "...", "file": "evidence/…json",
                 "rows": [{"label": "...", "path": "a.b[0].c", "of": "a.b[0].n", "upper": "…", "lower": "…", "unit": "…"}]}],
   "closing": ["абзац", ...]}
Путь: ключи через точку, индексы списков в квадратных скобках; `[key=value]` выбирает элемент списка по полю.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+)\]|\[([^=\]]+)=([^\]]*)\]")


def pick(doc, path: str):
    cur = doc
    for name, index, key, value in TOKEN.findall(path):
        if name:
            cur = cur[name]
        elif index:
            cur = cur[int(index)]
        else:
            found = [x for x in cur if str(x.get(key)) == value]
            if len(found) != 1:
                raise KeyError(f"{path}: элементов с {key}={value} найдено {len(found)}")
            cur = found[0]
    return cur


def fmt(x) -> str:
    if isinstance(x, bool) or x is None:
        return {True: "да", False: "нет", None: "—"}[x]
    if isinstance(x, int):
        return f"{x:,}".replace(",", " ")
    if isinstance(x, float):
        if x == 0:
            return "0"
        return f"{x:.4f}".rstrip("0").rstrip(".") if abs(x) >= 0.0001 else f"{x:.2e}"
    return str(x)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(sources: dict) -> str:
    out = [f"# {sources['title']}", ""]
    out += ["Файл собран командой `python scripts/benchmark_report.py` и вручную не редактируется.", ""]
    for para in sources.get("intro", []):
        out += [para, ""]
    for sec in sources["sections"]:
        path = ROOT / sec["file"]
        doc = json.loads(path.read_text(encoding="utf-8"))
        out += [f"## {sec['title']}", "", f"Статус: **{sec['status']}**. Источник: `{sec['file']}` (sha256 `{sha256_file(path)[:16]}…`).", ""]
        if sec.get("note"):
            out += [sec["note"], ""]
        out += ["| Показатель | Значение | Из скольких | Граница 95% |", "| --- | --- | --- | --- |"]
        for row in sec["rows"]:
            value = fmt(pick(doc, row["path"])) + (f" {row['unit']}" if row.get("unit") else "")
            of = fmt(pick(doc, row["of"])) if row.get("of") else "—"
            if row.get("upper"):
                bound = "не выше " + fmt(pick(doc, row["upper"]))
            elif row.get("lower"):
                bound = "не ниже " + fmt(pick(doc, row["lower"]))
            else:
                bound = "—"
            out.append(f"| {row['label']} | {value} | {of} | {bound} |")
        out.append("")
    for para in sources.get("closing", []):
        out += [para, ""]
    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sources", default="docs/benchmark_sources.json")
    ap.add_argument("--out", default="docs/benchmark.md")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    text = build(json.loads((ROOT / args.sources).read_text(encoding="utf-8")))
    target = ROOT / args.out
    if args.check:
        same = target.exists() and target.read_text(encoding="utf-8") == text
        print("отчёт совпадает с файлами оценки" if same else "отчёт НЕ совпадает с файлами оценки: пересоберите")
        return 0 if same else 1
    target.write_text(text, encoding="utf-8")
    print(f"{args.out}: разделов {text.count(chr(10) + '## ')}, строк {len(text.splitlines())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
