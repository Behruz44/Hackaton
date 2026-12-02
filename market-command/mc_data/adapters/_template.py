"""ШАБЛОН адаптера: скопируйте файл под именем источника и пройдите по пометкам «РЕШИТЬ».

    python -m mc_data.adapters._template <исходный файл> --region <регион> -o <плоский файл> --journal <журнал.json>

Шаблон рабочий: он читает самый простой случай — CSV «в длину», одна строка на значение, со столбцами
product, period, value (и необязательным code). Всё, что в источнике может значить разное, шаблон
не угадывает, а останавливается с отказом D_ADAPTER, пока вы не запишете решение в константах ниже.
Порядок работы и перечень ловушек — README.md этого каталога.

Что обязан делать любой адаптер (проверяет python -m mc_data.adapters.check):
  - одна ячейка источника -> либо одна строка плоского файла, либо одна запись в missing журнала;
  - значение переносится как есть; указатель source_locator позволяет найти ячейку в исходном файле;
  - всё замеченное (чужие буквы, расхождение единиц, пропуски) — в журнал, ничего не исправляется молча;
  - регион, единица и дата публикации не выдумываются: чего нет в файле, то задаётся параметром и
    записывается в журнал как заданное оператором, либо остаётся пустым.
"""
from __future__ import annotations

import argparse
import csv
import io
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..common import DataError, dump_json, read_bytes, relative_path_problem, run, sha256_bytes, write_output
from ..tidy import limited
from .base import JOURNAL_VERSION, decimal_text, mixed_script_words, month_period, write_tidy

TOOL = "mc_data.adapters._template"            # РЕШИТЬ: имя модуля нового адаптера

# ---- РЕШИТЬ по исходному файлу. Пока решение не записано, адаптер на таком месте останавливается. ----
ENCODING = "utf-8"                             # кодировка файла; частая альтернатива — cp1251
DELIMITER = ","                                # разделитель полей; частая альтернатива — ";"
COLUMNS = {"product": "product", "period": "period", "value": "value"}    # наш смысл -> заголовок в файле
CODE_COLUMN: str | None = "code"               # столбец кода товара или None, если кодов нет
UNIT: str | None = None                        # единица всего набора, например "сум/кг"; None — отказ
PERIOD = re.compile(r"^([0-9]{4})-([0-9]{2})$")    # вид периода; месяц ГГГГ-ММ. Для недель и кварталов — своя функция
ZERO_MEANS: str | None = None                  # "missing" — ноль значит «нет наблюдения»; "value" — ноль это значение
MISSING_MARKERS = frozenset({""})              # тексты, которые значат «нет наблюдения»: "", "-", "…", "н/д"
VALUE = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")   # запись числа; десятичная запятая и пробелы разрядов — решить отдельно


def parse_period(text: str) -> tuple[str, str, str] | None:
    """Период источника -> (метка, первый день, последний день) или None, если вид неизвестен."""
    m = PERIOD.match(text)
    if not m or not 1 <= int(m.group(2)) <= 12:
        return None
    start, end = month_period(int(m.group(1)), int(m.group(2)))
    return f"{m.group(1)}-{m.group(2)}", start, end


def adapt(raw: bytes, *, file_name: str, source_file: str, region: str, variable: str) -> tuple[list[dict], dict]:
    if UNIT is None:
        raise DataError("D_ADAPTER", f"{file_name}: единица измерения не задана (константа UNIT)")
    try:
        text = raw.decode(ENCODING)
    except UnicodeDecodeError as exc:
        raise DataError("D_ADAPTER", f"{file_name}: файл не в кодировке {ENCODING} (байт {exc.start})") from exc
    findings: list[dict] = []
    if text.startswith("\ufeff"):                  # метка BOM отбрасывается, и это записывается
        text = text[1:]
        findings.append({"kind": "bom_at_start", "note": "метка BOM в начале файла отброшена"})
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=DELIMITER, strict=True)
    try:
        records = list(reader)
    except csv.Error as exc:
        raise DataError("D_ADAPTER", f"{file_name}: строка {reader.line_num}: не разбирается как CSV ({exc})") from exc
    header = records[0] if records else None
    wanted = [*COLUMNS.values(), *([CODE_COLUMN] if CODE_COLUMN else [])]
    if header is None or any(header.count(c) != 1 for c in wanted):
        raise DataError("D_ADAPTER", f"{file_name}: в заголовке должны быть по одному разу столбцы {wanted}, найдено {header}")
    col = {name: header.index(title) for name, title in COLUMNS.items()}
    code_col = header.index(CODE_COLUMN) if CODE_COLUMN else None

    problems: list[str] = []
    rows: list[dict] = []
    missing: list[dict] = []
    products: dict[str, dict] = {}
    seen: dict[tuple[str, str], int] = {}
    cells = 0
    for line, fields in enumerate(records[1:], start=2):     # номер записи CSV; при переносах внутри кавычек — не номер строки файла
        if len(fields) != len(header):
            problems.append(f"строка {line}: полей {len(fields)}, в заголовке {len(header)}")
            continue
        cells += 1
        product, period_text, value_text = (fields[col[k]] for k in ("product", "period", "value"))
        code = fields[code_col] if code_col is not None else product
        period = parse_period(period_text)
        if not product or product != product.strip() or period is None:
            problems.append(f"строка {line}: пустое или неразобранное название товара либо период {period_text!r}")
            continue
        label, start, end = period
        if (code, label) in seen:
            problems.append(f"строка {line}: товар {code!r} и период {label} уже были в строке {seen[(code, label)]}: дубль")
            continue
        seen[(code, label)] = line
        entry = products.setdefault(code, {"code": code, "product": product, "unit": UNIT, "unit_source": "constant",
                                           "rows": 0, "missing": 0, "first_period": None, "last_period": None})
        if entry["product"] != product:
            problems.append(f"строка {line}: у кода {code!r} два названия: {entry['product']!r} и {product!r}")
            continue
        for word in mixed_script_words(product):
            findings.append({"kind": "mixed_script_word", "where": f"line:{line}", "word": word})
        locator = f"line:{line}"
        is_missing = value_text in MISSING_MARKERS
        if not is_missing:
            if not VALUE.match(value_text):
                problems.append(f"строка {line}: значение {value_text!r} не разобрано: решите, что оно значит "
                                "(десятичная запятая, пробелы разрядов, сноска, новый знак пропуска)")
                continue
            try:
                number = Decimal(value_text)
            except InvalidOperation:                                     # на случай изменённого вида числа
                problems.append(f"строка {line}: значение {value_text!r} не является числом")
                continue
            if number == 0:
                if ZERO_MEANS is None:
                    problems.append(f"строка {line}: значение 0 — решите, цена это или отсутствие наблюдения (ZERO_MEANS)")
                    continue
                is_missing = ZERO_MEANS == "missing"
            elif number < 0:
                problems.append(f"строка {line}: отрицательное значение {value_text!r}")
                continue
        if is_missing:
            missing.append({"code": code, "product": product, "period": label, "raw_value": value_text, "locator": locator})
            entry["missing"] += 1
            continue
        rows.append({"product": product, "region": region, "period_start": start, "period_end": end,
                     "variable": variable, "value": decimal_text(value_text), "unit": UNIT,
                     "source_file": source_file, "source_locator": locator, "published_at": ""})
        entry["rows"] += 1
        entry["first_period"] = min(filter(None, (entry["first_period"], label)))
        entry["last_period"] = max(filter(None, (entry["last_period"], label)))
    labels = [p["product"] for p in products.values()]
    problems += [f"название {name!r} стоит у нескольких кодов: дубль товара" for name in sorted(set(labels)) if labels.count(name) > 1]
    if problems:
        raise DataError("D_ADAPTER", limited([f"{file_name}: {p}" for p in problems]))

    findings.append({"kind": "region_not_in_source", "region": region, "note": "регион задан параметром адаптера"})
    findings.append({"kind": "no_publication_date_per_value", "note": "published_at пуст: даты публикации значений в файле нет"})
    journal = {
        "tool": TOOL, "journal_version": JOURNAL_VERSION,
        "input": {"file": file_name, "source_file": source_file, "bytes": len(raw), "sha256": sha256_bytes(raw)},
        "parameters": {"region": region, "variable": variable},
        "dataset": {"unit": UNIT},
        "counts": {"products": len(products), "cells": cells, "rows": len(rows), "missing": len(missing),
                   "findings": len(findings)},
        "rules": {"missing": f"нет наблюдения: тексты {sorted(MISSING_MARKERS)}; ноль — {ZERO_MEANS}",
                  "period": "период вида ГГГГ-ММ — календарный месяц", "unit": "единица задана константой UNIT",
                  "value": "число переносится в записи источника, без пересчёта"},
        "products": list(products.values()), "findings": findings, "missing": missing,
    }
    return rows, journal


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=f"python -m {TOOL}", allow_abbrev=False,
                                 description="Шаблон адаптера: CSV «в длину» -> плоский файл и журнал.")
    ap.add_argument("raw", help="исходный файл из каталога снимка")
    ap.add_argument("--region", required=True, help="регион, если его нет в файле: записывается в журнал как заданный")
    ap.add_argument("--variable", default="retail_price", help="имя переменной")
    ap.add_argument("--snapshot-dir", help="каталог снимка (по умолчанию каталог исходного файла)")
    ap.add_argument("-o", "--out", required=True, help="плоский файл")
    ap.add_argument("--journal", required=True, help="журнал адаптера JSON")
    a = ap.parse_args(argv)

    raw_path = Path(a.raw)
    snapshot_dir = Path(a.snapshot_dir) if a.snapshot_dir else raw_path.parent
    try:
        source_file = raw_path.resolve().relative_to(snapshot_dir.resolve()).as_posix()
    except ValueError:
        raise DataError("D_USAGE", f"{raw_path.name}: исходный файл лежит вне каталога снимка {snapshot_dir.name}") from None
    if relative_path_problem(source_file):
        raise DataError("D_USAGE", f"{raw_path.name}: {relative_path_problem(source_file)}")
    rows, journal = adapt(read_bytes(raw_path, "D_ADAPTER"), file_name=raw_path.name, source_file=source_file,
                          region=a.region, variable=a.variable)
    out = Path(a.out)
    tidy_sha256, parsed = write_tidy(out, rows)
    journal["output"] = {"file": out.name, "sha256": tidy_sha256, "rows": len(parsed)}
    write_output(Path(a.journal), dump_json(journal))
    c = journal["counts"]
    print(f"строк: {c['rows']}; пропусков: {c['missing']}; товаров: {c['products']}; находок: {c['findings']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
