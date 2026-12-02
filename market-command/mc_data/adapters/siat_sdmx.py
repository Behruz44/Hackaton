"""Адаптер выгрузки портала siat.stat.uz (файлы вида sdmx_data_<номер набора>.json).

    python -m mc_data.adapters.siat_sdmx <исходный файл> --region <регион> -o <плоский файл> --journal <журнал.json>
        [--variable retail_price_stores] [--name-lang ru] [--snapshot-dir <каталог снимка>]

Что адаптер знает о файле (проверено на наборе 1329; любое отклонение — отказ D_ADAPTER, а не догадка):
  - JSON: массив из одного объекта с ключами metadata и data;
  - metadata: записи name_<язык> / value_<язык> на четырёх языках (uz, ru, en, uzc);
  - data: по объекту на товар: Code, Klassifikator, Klassifikator_ru, Klassifikator_en, Klassifikator_uzc
    и ключи периодов вида ГГГГ-MММ со значением-числом.

Что делает и чего не делает:
  - Период. Буква в ключе периода может быть латинской M или кириллической М: период нормализуется,
    каждое место с кириллической буквой записывается в журнал. Два ключа одного товара, дающие один
    период, — отказ.
  - Нет наблюдения. Значение 0 строкой не становится: это отсутствие наблюдения, а не цена.
    Каждая такая ячейка перечислена в журнале пропусков. Отрицательное число, null, строка — отказ.
  - Единица. Берётся из названия товара, если в скобках названия стоит известное указание («1 литр»,
    «10 штук»), иначе из метаданных набора. Расхождение названия с метаданными — находка в журнале.
    Неизвестное содержимое скобок или несогласие между языками — отказ.
  - Регион. В файле территории нет. Регион задаётся параметром и записывается в журнал как заданный
    оператором, а не прочитанный из файла.
  - Дата публикации. У отдельных значений её нет; поле published_at остаётся пустым. Даты уровня набора
    (первая публикация, последнее изменение) переносятся только в журнал.
  - Значение. Число переносится в той записи, в какой стоит в файле; ничего не пересчитывается.
  - Сведения о должностном лице (имя, телефон, почта) из метаданных в журнал не копируются.

Сеть и текущее время не используются.
"""
from __future__ import annotations

import argparse
import re
from decimal import Decimal
from pathlib import Path

from ..common import DataError, dump_json, read_bytes, relative_path_problem, run, sha256_bytes, write_output
from ..tidy import limited
from .base import (JOURNAL_VERSION, decimal_text, is_number, json_pointer, load_json_strict, mixed_script_words,
                   month_period, write_tidy)

TOOL = "mc_data.adapters.siat_sdmx"
LANGS = ("uz", "ru", "en", "uzc")
ITEM_FIELDS = ("Code", "Klassifikator", "Klassifikator_ru", "Klassifikator_en", "Klassifikator_uzc")
NAME_FIELD = {"uz": "Klassifikator", "ru": "Klassifikator_ru", "en": "Klassifikator_en", "uzc": "Klassifikator_uzc"}
# Буква в ключе периода: латинская M (U+004D) или кириллическая М (U+041C).
PERIOD_KEY = re.compile("^([0-9]{4})-([M\u041c])([0-9]{2})$")
CYRILLIC_EM = "\u041c"
HINT = re.compile(r"\(([^()]*)\)")

# Единица набора из метаданных: текст источника -> единица плоского файла. Неизвестный текст — отказ.
UNIT_OF_METADATA = {
    "1 kg so\u2018mda": "сум/кг", "В сумах за кг": "сум/кг", "In soums for kilogram": "сум/кг", "1 кг сўмда": "сум/кг",
}
# Указание единицы в скобках названия товара (без пробелов по краям) -> единица плоского файла.
UNIT_OF_NAME_HINT = {
    "1 litr": "сум/л", "1 литр": "сум/л", "1 liter": "сум/л",
    "10 dona": "сум/10 шт", "10 штук": "сум/10 шт", "10 pieces": "сум/10 шт", "10 дона": "сум/10 шт",
}
# Содержимое скобок в названии, которое единицей не является (уточнение названия). Для набора 1329 таких нет.
NOT_A_UNIT: frozenset[str] = frozenset()
# Записи метаданных, которые переносятся в журнал (по name_en). Остальные не копируются:
# среди них имя, телефон и почта должностного лица.
METADATA_TO_JOURNAL = {
    "Date of first publication": "first_publication_date",
    "Last modified date": "last_modified_date",
    "Indicator identification number (code)": "indicator_code",
    "Indicator name": "indicator_name",
    "Periodicity": "periodicity",
    "Unit of measurement": "unit_of_measurement",
    "Official statistics preparer": "preparer",
    "Primary source of information": "primary_source",
    "Note": "note",
    "Calculation methodology (briefly)": "methodology",
}


def _fail(name: str, messages) -> DataError:
    messages = [messages] if isinstance(messages, str) else messages
    return DataError("D_ADAPTER", limited([f"{name}: {m}" for m in messages]))


def _metadata(entries, name: str) -> tuple[dict, str, list[str], list[dict]]:
    """Сведения о наборе для журнала, единица набора, имена непереносимых записей, находки."""
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise _fail(name, "metadata: ожидается список объектов")
    wanted = {f"{kind}_{lang}" for kind in ("name", "value") for lang in LANGS}
    dataset: dict[str, dict] = {}
    skipped: list[str] = []
    findings: list[dict] = []
    for i, entry in enumerate(entries):
        if set(entry) != wanted or not all(isinstance(v, str) for v in entry.values()):
            raise _fail(name, f"metadata[{i}]: ожидаются текстовые поля name_ и value_ на языках {', '.join(LANGS)}")
        key = METADATA_TO_JOURNAL.get(entry["name_en"])
        # подписи полей проверяются у всех записей, значения — только у переносимых в журнал
        for field in sorted(f for f in entry if key is not None or f.startswith("name_")):
            for word in mixed_script_words(entry[field]):
                findings.append({"kind": "mixed_script_word", "where": json_pointer(0, "metadata", i, field), "word": word})
        if key is None:
            skipped.append(entry["name_en"])
            continue
        if key in dataset:
            raise _fail(name, f"metadata[{i}]: запись «{entry['name_en']}» повторяется")
        dataset[key] = {lang: entry[f"value_{lang}"] for lang in LANGS}
    for required in ("unit_of_measurement", "periodicity"):
        if required not in dataset:
            raise _fail(name, f"metadata: нет записи «{[k for k, v in METADATA_TO_JOURNAL.items() if v == required][0]}»")
    if dataset["periodicity"]["en"] != "monthly":
        raise _fail(name, f"metadata: периодичность «{dataset['periodicity']['en']}», адаптер читает только месячные наборы")
    texts = dataset["unit_of_measurement"]
    unknown = sorted(t for t in texts.values() if t not in UNIT_OF_METADATA)
    if unknown:
        raise _fail(name, f"metadata: неизвестная единица измерения {unknown}; допишите её в UNIT_OF_METADATA")
    units = {UNIT_OF_METADATA[t] for t in texts.values()}
    if len(units) != 1:
        raise _fail(name, f"metadata: единица измерения на разных языках разная: {sorted(texts.values())}")
    return dataset, units.pop(), skipped, findings


def _unit(item: dict, dataset_unit: str, where: str) -> tuple[str, str, dict | None]:
    """Единица товара, её происхождение (name или metadata) и находка о расхождении с метаданными."""
    hints = {lang: [h.strip() for h in HINT.findall(item[NAME_FIELD[lang]]) if h.strip() not in NOT_A_UNIT]
             for lang in LANGS}
    if not any(hints.values()):
        return dataset_unit, "metadata", None
    flat = [h for hs in hints.values() for h in hs]
    unknown = sorted({h for h in flat if h not in UNIT_OF_NAME_HINT})
    if unknown:
        raise DataError("D_ADAPTER", f"{where}: скобки в названии с неизвестным содержимым {unknown}; "
                                     "если это единица, допишите её в UNIT_OF_NAME_HINT, если нет — в NOT_A_UNIT")
    units = {UNIT_OF_NAME_HINT[h] for h in flat}
    if len(units) != 1 or any(len(hs) != 1 for hs in hints.values()):
        raise DataError("D_ADAPTER", f"{where}: указание единицы в названии не согласовано между языками: {hints}")
    unit = units.pop()
    finding = None
    if unit != dataset_unit:
        finding = {"kind": "unit_in_name_differs_from_metadata", "where": where, "code": item["Code"],
                   "name_hints": {lang: hs[0] for lang, hs in hints.items()},
                   "unit_from_name": unit, "unit_from_metadata": dataset_unit}
    return unit, "name", finding


def adapt(raw: bytes, *, file_name: str, source_file: str, region: str, variable: str, name_lang: str) -> tuple[list[dict], dict]:
    """Исходные байты -> строки плоского файла и журнал адаптера (без сведений о выходном файле)."""
    doc = load_json_strict(raw, file_name)
    if not (isinstance(doc, list) and len(doc) == 1 and isinstance(doc[0], dict) and set(doc[0]) == {"metadata", "data"}):
        raise _fail(file_name, "ожидается массив из одного объекта с ключами metadata и data")
    dataset, dataset_unit, skipped, findings = _metadata(doc[0]["metadata"], file_name)
    items = doc[0]["data"]
    if not isinstance(items, list) or not items:
        raise _fail(file_name, "data: ожидается непустой список товаров")

    problems: list[str] = []
    rows: list[dict] = []
    products: list[dict] = []
    missing: list[dict] = []
    cyrillic: dict[str, dict] = {}
    key_sequences: dict[tuple, list[int]] = {}
    cells = 0
    for i, item in enumerate(items):
        where = json_pointer(0, "data", i)
        if not isinstance(item, dict) or not all(isinstance(item.get(f), str) and item[f] for f in ITEM_FIELDS):
            problems.append(f"{where}: ожидается объект с непустыми текстовыми полями {', '.join(ITEM_FIELDS)}")
            continue
        code, product = item["Code"], item[NAME_FIELD[name_lang]]
        keys = [k for k in item if k not in ITEM_FIELDS]
        unknown = [k for k in keys if not PERIOD_KEY.match(k) or not 1 <= int(k[-2:]) <= 12]
        if unknown:
            problems.append(f"{where} (код {code}): ключи не являются периодами вида ГГГГ-MММ: {unknown}")
            continue
        try:
            unit, unit_source, unit_finding = _unit(item, dataset_unit, f"{where} (код {code})")
        except DataError as exc:
            problems += exc.messages
            continue
        if unit_finding:
            findings.append(unit_finding)
        for lang in LANGS:
            for word in mixed_script_words(item[NAME_FIELD[lang]]):
                findings.append({"kind": "mixed_script_word", "where": json_pointer(0, "data", i, NAME_FIELD[lang]), "word": word})
        key_sequences.setdefault(tuple(keys), []).append(i)

        seen_periods: dict[str, str] = {}
        first = last = None
        n_rows = n_missing = 0
        for key in keys:
            year, letter, month = PERIOD_KEY.match(key).groups()
            period = f"{year}-{month}"
            cells += 1
            if letter == CYRILLIC_EM:
                entry = cyrillic.setdefault(key, {"kind": "cyrillic_letter_in_period_key", "key": key,
                                                  "normalized": f"{year}-M{month}", "item_indexes": []})
                entry["item_indexes"].append(i)
            if period in seen_periods:
                problems.append(f"{where} (код {code}): ключи {seen_periods[period]!r} и {key!r} дают один период {period}")
                continue
            seen_periods[period] = key
            value = item[key]
            locator = json_pointer(0, "data", i, key)
            if not is_number(value) or value < 0:
                problems.append(f"{locator} (код {code}): значение {value!r} не является ценой и не является нулём-пропуском")
                continue
            if value == 0:
                missing.append({"code": code, "product": product, "period": period, "key": key,
                                "raw_value": decimal_text(value), "locator": locator})
                n_missing += 1
                continue
            start, end = month_period(int(year), int(month))
            rows.append({"product": product, "region": region, "period_start": start, "period_end": end,
                         "variable": variable, "value": decimal_text(value), "unit": unit,
                         "source_file": source_file, "source_locator": locator, "published_at": ""})
            n_rows += 1
            first = period if first is None or period < first else first
            last = period if last is None or period > last else last
        products.append({"index": i, "code": code, "product": product,
                         "names": {lang: item[NAME_FIELD[lang]] for lang in LANGS},
                         "unit": unit, "unit_source": unit_source, "period_keys": len(keys),
                         "rows": n_rows, "missing": n_missing, "first_period": first, "last_period": last})

    for field, label in (("code", "код товара"), ("product", f"название товара ({name_lang})")):
        seen: dict[str, int] = {}
        for p in products:
            if p[field] in seen:
                problems.append(f"{json_pointer(0, 'data', p['index'])}: {label} {p[field]!r} уже встречался в "
                                f"{json_pointer(0, 'data', seen[p[field]])}: дубль товара")
            seen.setdefault(p[field], p["index"])
    if problems:
        raise _fail(file_name, problems)

    findings += sorted(cyrillic.values(), key=lambda f: f["key"])
    for f in findings:
        if f["kind"] == "cyrillic_letter_in_period_key":
            f["places"] = len(f["item_indexes"])
    widths = sorted({len(p["code"]) for p in products})
    if len(widths) > 1:
        findings.append({"kind": "code_width_inconsistent", "widths": widths,
                         "codes_by_width": {str(w): [p["code"] for p in products if len(p["code"]) == w] for w in widths}})
    if len(key_sequences) > 1:
        findings.append({"kind": "period_keys_differ_between_items", "distinct_key_sequences": len(key_sequences)})
    findings.append({"kind": "region_not_in_source", "region": region,
                     "note": "территории в файле нет; регион задан параметром адаптера"})
    findings.append({"kind": "no_publication_date_per_value",
                     "note": "у значений нет своей даты публикации; published_at пуст, даты уровня набора — в dataset"})

    journal = {
        "tool": TOOL,
        "journal_version": JOURNAL_VERSION,
        "input": {"file": file_name, "source_file": source_file, "bytes": len(raw), "sha256": sha256_bytes(raw)},
        "parameters": {"region": region, "variable": variable, "name_lang": name_lang},
        "dataset": {**dataset, "metadata_entries": len(doc[0]["metadata"]),
                    "metadata_entries_not_copied": skipped, "unit": dataset_unit},
        "counts": {"products": len(products), "cells": cells, "rows": len(rows), "missing": len(missing),
                   "findings": len(findings),
                   "cyrillic_period_keys": len(cyrillic), "cyrillic_period_key_places": sum(len(c["item_indexes"]) for c in cyrillic.values())},
        "rules": {
            "missing": "значение 0 — отсутствие наблюдения: строкой не становится, перечислено в missing",
            "period": "ключ ГГГГ-MММ, буква M латинская или кириллическая; период — календарный месяц",
            "unit": "из скобок в названии товара, иначе из метаданных набора",
            "value": "число переносится в записи источника, без пересчёта",
        },
        "products": products,
        "findings": findings,
        "missing": missing,
    }
    return rows, journal


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=f"python -m {TOOL}", allow_abbrev=False,
                                 description="Выгрузка siat.stat.uz (sdmx_data_<N>.json) -> плоский файл и журнал адаптера.")
    ap.add_argument("raw", help="исходный файл из каталога снимка")
    ap.add_argument("--region", required=True, help="регион: в файле его нет, задаётся явно и записывается в журнал")
    ap.add_argument("--variable", default="retail_price_stores", help="имя переменной (по умолчанию retail_price_stores)")
    ap.add_argument("--name-lang", choices=LANGS, default="ru", help="язык названия товара (по умолчанию ru)")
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
                          region=a.region, variable=a.variable, name_lang=a.name_lang)
    out = Path(a.out)
    tidy_sha256, parsed = write_tidy(out, rows)
    journal["output"] = {"file": out.name, "sha256": tidy_sha256, "rows": len(parsed)}
    write_output(Path(a.journal), dump_json(journal))
    c = journal["counts"]
    print(f"строк: {c['rows']}; пропусков: {c['missing']}; товаров: {c['products']}; находок: {c['findings']}; "
          f"плоский файл: {out.name}; журнал: {Path(a.journal).name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
