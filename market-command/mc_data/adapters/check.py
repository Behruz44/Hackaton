"""Проверка выхода адаптера: плоский файл и журнал согласованы между собой.

    python -m mc_data.adapters.check <плоский файл> <журнал адаптера.json>

Проверяется то, что не зависит от источника:
  - плоский файл читается штатным читателем, точки ряда не повторяются, указатели на ячейки не повторяются;
  - журнал содержит разделы input, counts, products, findings, missing, output;
  - ячеек = строк + пропусков; счётчики журнала равны длинам его разделов и числу строк плоского файла;
  - sha256 плоского файла равен записанному в журнале;
  - товары журнала и плоского файла — одни и те же; коды и названия не повторяются;
  - ни один пропуск журнала не стоит на точке, у которой есть строка;
  - значений не больше нуля в плоском файле нет (для цен ноль — не значение).

Код возврата 0 — расхождений не найдено среди перечисленных проверок, 1 — найдены, 2 — входы не читаются.
Верно ли адаптер понял смысл столбцов источника, эта команда не проверяет.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..common import DataError, read_bytes, run, sha256_bytes, to_date
from ..tidy import duplicate_keys, limited, read_tidy

SECTIONS = {"input": dict, "counts": dict, "products": list, "findings": list, "missing": list, "output": dict}


def check(rows, journal: dict, tidy_sha256: str) -> list[str]:
    problems = [f"журнал: нет раздела {name} нужного вида" for name, kind in SECTIONS.items()
                if not isinstance(journal.get(name), kind)]
    if problems:
        return problems
    counts, products, missing = journal["counts"], journal["products"], journal["missing"]
    for key in ("products", "cells", "rows", "missing", "findings"):
        if not isinstance(counts.get(key), int):
            problems.append(f"журнал: counts.{key} не является целым числом")
    if problems:
        return problems

    def same(what: str, a, b) -> None:
        if a != b:
            problems.append(f"{what}: {a} и {b}")

    same("строк в журнале (counts.rows) и в плоском файле", counts["rows"], len(rows))
    same("строк в журнале (output.rows) и в плоском файле", journal["output"].get("rows"), len(rows))
    same("ячеек источника и суммы строк и пропусков", counts["cells"], counts["rows"] + counts["missing"])
    same("counts.missing и длины раздела missing", counts["missing"], len(missing))
    same("counts.products и длины раздела products", counts["products"], len(products))
    same("counts.findings и длины раздела findings", counts["findings"], len(journal["findings"]))
    same("sha256 плоского файла в журнале и на диске", journal["output"].get("sha256"), tidy_sha256)
    same("суммы products[].rows и числа строк", sum(p.get("rows", 0) for p in products), len(rows))
    same("суммы products[].missing и числа пропусков", sum(p.get("missing", 0) for p in products), len(missing))
    for field in ("code", "product"):
        values = [p.get(field) for p in products]
        problems += [f"журнал: {field} {v!r} повторяется в products" for v in sorted({v for v in values if values.count(v) > 1}, key=str)]
    same("товаров со строками в журнале и товаров в плоском файле",
         sorted(p["product"] for p in products if p.get("rows")), sorted({r.product for r in rows}))

    problems += [f"плоский файл: строки {', '.join(str(r.line) for r in group)} описывают одну точку ряда"
                 for group in duplicate_keys(rows).values()]
    locators: dict[tuple[str, str], int] = {}
    for r in rows:
        key = (r.source_file, r.source_locator)
        if key in locators:
            problems.append(f"плоский файл: строки {locators[key]} и {r.line} ссылаются на одну ячейку {r.source_locator}")
        locators.setdefault(key, r.line)
        if r.decimal <= 0:
            problems.append(f"плоский файл: строка {r.line}: значение {r.value_text} не больше нуля")
    points = {(r.product, r.period_start[:7]) for r in rows} | {(r.product, r.period_start) for r in rows}
    for m in missing:
        if (m.get("product"), m.get("period")) in points:
            problems.append(f"журнал: пропуск {m.get('code')} {m.get('period')} стоит на точке, у которой есть строка")
    for r in rows:
        if to_date(r.period_start) > to_date(r.period_end):
            problems.append(f"плоский файл: строка {r.line}: начало периода позже конца")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_data.adapters.check", allow_abbrev=False,
                                 description="Согласованность плоского файла и журнала адаптера.")
    ap.add_argument("tidy", help="плоский файл")
    ap.add_argument("journal", help="журнал адаптера JSON")
    a = ap.parse_args(argv)
    tidy_path, journal_path = Path(a.tidy), Path(a.journal)
    rows = read_tidy(tidy_path)
    try:
        journal = json.loads(read_bytes(journal_path, "D_ADAPTER").decode("utf-8"))
    except ValueError as exc:
        raise DataError("D_ADAPTER", f"{journal_path.name}: не разбирается как JSON ({exc})") from exc
    if not isinstance(journal, dict):
        raise DataError("D_ADAPTER", f"{journal_path.name}: ожидается объект JSON")
    problems = check(rows, journal, sha256_bytes(read_bytes(tidy_path, "D_TIDY")))
    for line in limited(problems):
        print(line)
    if problems:
        print(f"расхождений: {len(problems)}")
        return 1
    c = journal["counts"]
    print(f"OK: ячеек {c['cells']} = строк {c['rows']} + пропусков {c['missing']}; товаров {c['products']}; "
          f"находок {c['findings']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
