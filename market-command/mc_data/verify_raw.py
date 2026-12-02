"""Сверка двух выгрузок одного набора siat.stat.uz: байты, структура и каждое значение.

    python -m mc_data.verify_raw --first <путь> --second <путь> -o evidence/w1/redownload_<дата>.json
        [--second-origin "<кем, когда и как получена вторая копия>"]

Зачем: независимая повторная выгрузка должна либо совпасть с первой байт в байт, либо показать, что именно
источник изменил. Команда сравнивает два файла; независима ли вторая копия от первой, она знать не может.
Это записывает тот, кто запускает (--second-origin): без этой записи совпадение означает только «два файла
одинаковы», а не «выгрузка подтверждена». Отчёт говорит:
  - sha256 и размер обоих файлов; если файлы совпадают побайтно — это записано первой строкой вывода;
  - структура: записи метаданных, товары (добавлены, убраны, переименованы), периоды (добавлены, убраны,
    изменилось написание ключа);
  - значения по каждой общей ячейке «товар, месяц»: сколько не изменилось, сколько пересмотрено (ревизии),
    сколько появилось и исчезло; все изменившиеся ячейки перечислены.

Сравниваются сами файлы, а не их пересказ адаптером. Ключ периода ГГГГ-MММ читается с латинской или
кириллической буквой; ноль означает «наблюдения нет», как в адаптере.
Значения записей метаданных о должностном лице (имя, телефон, почта) в отчёт не попадают: о них сообщается
только, изменились они или нет.

Код возврата 0 — файлы совпадают побайтно; 1 — различаются (отчёт записан); 2 — файл не читается как выгрузка.
Время не используется: дата в имени отчёта задаётся тем, кто запускает команду.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path

from .adapters.base import decimal_text, is_number, load_json_strict
from .adapters.siat_sdmx import ITEM_FIELDS, LANGS, METADATA_TO_JOURNAL, NAME_FIELD, PERIOD_KEY
from .common import DataError, dump_json, read_bytes, run, sha256_bytes, write_output
from .tidy import limited

TOOL = "mc_data.verify_raw"


def parse(raw: bytes, name: str) -> dict:
    """Содержимое выгрузки в сравнимом виде. Любое отклонение от известного вида файла — отказ D_VERIFY."""
    try:
        doc = load_json_strict(raw, name)
    except DataError as exc:
        raise DataError("D_VERIFY", exc.messages) from exc
    if not (isinstance(doc, list) and len(doc) == 1 and isinstance(doc[0], dict) and set(doc[0]) == {"metadata", "data"}
            and isinstance(doc[0]["metadata"], list) and isinstance(doc[0]["data"], list)):
        raise DataError("D_VERIFY", f"{name}: ожидается массив из одного объекта со списками metadata и data")
    problems: list[str] = []
    metadata: dict[str, dict] = {}
    for i, entry in enumerate(doc[0]["metadata"]):
        if not isinstance(entry, dict) or not isinstance(entry.get("name_en"), str) or entry["name_en"] in metadata:
            problems.append(f"metadata[{i}]: нет поля name_en или запись повторяется")
            continue
        metadata[entry["name_en"]] = entry
    products: dict[str, dict] = {}
    for i, item in enumerate(doc[0]["data"]):
        if not isinstance(item, dict) or not all(isinstance(item.get(f), str) for f in ITEM_FIELDS):
            problems.append(f"data[{i}]: нет текстовых полей {', '.join(ITEM_FIELDS)}")
            continue
        code = item["Code"]
        if code in products:
            problems.append(f"data[{i}]: код {code!r} повторяется")
            continue
        cells: dict[str, tuple[str, Decimal]] = {}
        for key, value in item.items():
            if key in ITEM_FIELDS:
                continue
            m = PERIOD_KEY.match(key)
            if not m or not is_number(value) or value < 0:
                problems.append(f"data[{i}] (код {code}): ключ {key!r} не период или значение {value!r} не число")
                continue
            period = f"{m.group(1)}-{m.group(3)}"
            if period in cells:
                problems.append(f"data[{i}] (код {code}): два ключа дают один период {period}")
                continue
            cells[period] = (key, Decimal(value))
        products[code] = {"index": i, "names": {lang: item[NAME_FIELD[lang]] for lang in LANGS}, "cells": cells}
    if problems:
        raise DataError("D_VERIFY", limited([f"{name}: {p}" for p in problems]))
    return {"metadata": metadata, "products": products}


def _value(v: Decimal | None) -> str | None:
    """Значение для отчёта: запись числа из файла; None — наблюдения нет (в файле ноль или ячейки нет)."""
    return None if v is None or v == 0 else decimal_text(v)


def compare(first: dict, second: dict) -> dict:
    # --- метаданные: значения записей вне списка переносимых (должностное лицо) не раскрываются
    m1, m2 = first["metadata"], second["metadata"]
    changed, private_changed = [], False
    for name in [n for n in m1 if n in m2]:
        if m1[name] == m2[name]:
            continue
        if name in METADATA_TO_JOURNAL:
            changed.append({"name_en": name,
                            "first": {lang: m1[name].get(f"value_{lang}") for lang in LANGS},
                            "second": {lang: m2[name].get(f"value_{lang}") for lang in LANGS}})
        else:
            private_changed = True
    metadata = {"entries_first": len(m1), "entries_second": len(m2),
                "added": [n for n in m2 if n not in m1], "removed": [n for n in m1 if n not in m2],
                "changed": changed, "entries_not_shown_changed": private_changed}

    # --- товары
    p1, p2 = first["products"], second["products"]
    common = [c for c in p1 if c in p2]
    renamed = [{"code": c, "first": p1[c]["names"], "second": p2[c]["names"]} for c in common
               if p1[c]["names"] != p2[c]["names"]]
    products = {"first": len(p1), "second": len(p2),
                "added": [{"code": c, "name_ru": p2[c]["names"]["ru"]} for c in p2 if c not in p1],
                "removed": [{"code": c, "name_ru": p1[c]["names"]["ru"]} for c in p1 if c not in p2],
                "renamed": renamed,
                "order_changed": [c for c in p1 if c in p2] != [c for c in p2 if c in p1]}

    # --- периоды
    grid1 = sorted({p for item in p1.values() for p in item["cells"]})
    grid2 = sorted({p for item in p2.values() for p in item["cells"]})
    keys1 = {p: sorted({item["cells"][p][0] for item in p1.values() if p in item["cells"]}) for p in grid1}
    keys2 = {p: sorted({item["cells"][p][0] for item in p2.values() if p in item["cells"]}) for p in grid2}
    periods = {"first": len(grid1), "second": len(grid2),
               "first_range": [grid1[0], grid1[-1]] if grid1 else None,
               "second_range": [grid2[0], grid2[-1]] if grid2 else None,
               "added": [p for p in grid2 if p not in keys1], "removed": [p for p in grid1 if p not in keys2],
               "key_spelling_changed": [{"period": p, "first": keys1[p], "second": keys2[p]}
                                        for p in grid1 if p in keys2 and keys1[p] != keys2[p]]}

    # --- значения
    counts = {"cells_compared": 0, "unchanged": 0, "unchanged_missing": 0, "revised": 0, "appeared": 0,
              "disappeared": 0, "cells_only_in_second": 0, "values_only_in_second": 0,
              "cells_only_in_first": 0, "values_only_in_first": 0}
    changes = []
    for code in common:
        c1, c2 = p1[code]["cells"], p2[code]["cells"]
        for period in sorted(set(c1) | set(c2)):
            a = c1[period][1] if period in c1 else None
            b = c2[period][1] if period in c2 else None
            if a is None or b is None:                       # ячейка есть только в одном файле
                side = "second" if a is None else "first"
                counts[f"cells_only_in_{side}"] += 1
                counts[f"values_only_in_{side}"] += _value(b if a is None else a) is not None
                continue
            counts["cells_compared"] += 1
            va, vb = _value(a), _value(b)
            if a == b:
                counts["unchanged_missing" if va is None else "unchanged"] += 1
                continue
            kind = "appeared" if va is None else "disappeared" if vb is None else "revised"
            counts[kind] += 1
            changes.append({"code": code, "name_ru": p2[code]["names"]["ru"], "period": period, "kind": kind,
                            "first": va, "second": vb})
    for code, item, side in ([(c, p2[c], "second") for c in p2 if c not in p1]
                             + [(c, p1[c], "first") for c in p1 if c not in p2]):
        counts[f"cells_only_in_{side}"] += len(item["cells"])
        counts[f"values_only_in_{side}"] += sum(_value(v) is not None for _, v in item["cells"].values())
    structure_same = (not metadata["added"] and not metadata["removed"] and not products["added"]
                      and not products["removed"] and not renamed and not products["order_changed"]
                      and not periods["added"] and not periods["removed"] and not periods["key_spelling_changed"])
    return {"structure_identical": structure_same,
            "metadata_identical": not changed and not private_changed and not metadata["added"] and not metadata["removed"],
            "values_identical": not changes and not counts["cells_only_in_first"] and not counts["cells_only_in_second"],
            "structure": {"metadata": metadata, "products": products, "periods": periods},
            "values": {**counts, "changes": changes}}


def conclusion(byte_identical: bool, result: dict) -> str:
    if byte_identical:
        return "файлы совпадают побайтно"
    v, s = result["values"], result["structure"]
    if result["values_identical"] and result["structure_identical"] and result["metadata_identical"]:
        return "байты различаются, но структура, метаданные и все значения одинаковы (различается только запись файла)"
    parts = [f"пересмотрено значений: {v['revised']}", f"появилось: {v['appeared']}", f"исчезло: {v['disappeared']}",
             f"периодов добавлено: {len(s['periods']['added'])}", f"убрано: {len(s['periods']['removed'])}",
             f"товаров добавлено: {len(s['products']['added'])}", f"убрано: {len(s['products']['removed'])}"]
    if not result["metadata_identical"]:
        parts.append("метаданные изменились")
    return "файлы различаются: " + "; ".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=f"python -m {TOOL}", allow_abbrev=False,
                                 description="Сверка двух выгрузок набора siat.stat.uz.")
    ap.add_argument("--first", required=True, help="первая выгрузка (та, по которой собраны выходы)")
    ap.add_argument("--second", required=True, help="повторная выгрузка")
    ap.add_argument("--second-origin", help="кем, когда и как получена вторая копия (записывается в отчёт как сказано)")
    ap.add_argument("-o", "--out", required=True, help="отчёт JSON, например evidence/w1/redownload_<дата>.json")
    a = ap.parse_args(argv)

    files = {}
    for side in ("first", "second"):
        path = Path(getattr(a, side))
        raw = read_bytes(path, "D_VERIFY")
        files[side] = {"path": path, "raw": raw, "info": {"file": path.name, "bytes": len(raw), "sha256": sha256_bytes(raw)}}
    byte_identical = files["first"]["raw"] == files["second"]["raw"]
    result = compare(parse(files["first"]["raw"], files["first"]["path"].name),
                     parse(files["second"]["raw"], files["second"]["path"].name))
    text = conclusion(byte_identical, result)
    origin = a.second_origin.strip() if a.second_origin and a.second_origin.strip() else None
    report = {"tool": TOOL, "first": files["first"]["info"], "second": files["second"]["info"],
              "second_origin": origin,
              "independence": ("происхождение второй копии записано со слов запускавшего; программа его не проверяет"
                               if origin else
                               "происхождение второй копии не указано: совпадение показывает только, что два файла "
                               "одинаковы, и не подтверждает выгрузку"),
              "byte_identical": byte_identical, "conclusion": text,
              "rules": {"missing": "ноль в файле означает «наблюдения нет»",
                        "period_key": "ключ ГГГГ-MММ читается с латинской или кириллической буквой",
                        "not_shown": "значения записей метаданных о должностном лице в отчёт не попадают"},
              **result}
    write_output(Path(a.out), dump_json(report))
    print(f"{text}; отчёт: {Path(a.out).name}")
    return 0 if byte_identical else 1


if __name__ == "__main__":
    raise SystemExit(run(main))
