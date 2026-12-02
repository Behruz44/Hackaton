"""Индекс цен: элементарный невзвешенный индекс Джевонса по фиксированной корзине.

    python -m mc_data.index <observations.json> --declared <объявление.json> --products <журнал адаптера.json>
        -o <передача.json> [--csv <таблица.csv>] [--report <отчёт.json>]
        [--window-start ГГГГ-ММ] [--window-end ГГГГ-ММ] [--base ГГГГ-ММ]

Определение, состав корзин и ограничения — mc_data/INDEX.md. Коротко:
  - корзина объявлена списком кодов; в расчёт входит товар с действующим наблюдением в каждом месяце окна;
    товар с пропуском выпадает на всё окно и перечисляется в отчёте, пропуски не заполняются;
  - значение индекса считает функция реестра jevons_index (mc_contracts/calc.py); здесь арифметики нет;
  - каждое значение — запись calculation со ссылками на записи observation; передача самодостаточна
    и перед записью проверяется валидатором контрактов.

Отказ D_INDEX вместо расчёта: период не календарный месяц; два действующих наблюдения на товар и месяц;
значение не больше нуля; смена единицы товара внутри окна; код, которого нет в таблице товаров (если объявление
не разрешает такому товару выпасть); название товара не то, что ожидалось в объявлении; синтетические и
несинтетические наблюдения вперемешку.

Подпись индекса — одна на весь проект: INDEX_LABEL_TEMPLATE ниже. В передачу, таблицу, отчёт и манифест сборки
она попадает только через функцию index_label(); в текстах рядом её повторять нельзя.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import io
import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

from mc_contracts import calc
from mc_contracts.hashing import canonical, content_hash, sha256_hex
from mc_contracts.validate import validate

from .common import DataError, dump_json, read_bytes, run, sha256_bytes, write_output
from .convert import SCHEMA_VERSION, refuse_synthetic_handoff
from .tidy import limited

TOOL = "mc_data.index"
FUNCTION = "jevons_index"

# Каноническая подпись индекса (решение владельца от 26.11.2026: индекс сохраняется с подписью, что он не ИПЦ).
# Единственное место, где записана формулировка. Число товаров подставляется из расчёта: это число товаров,
# вошедших в базовую корзину (первую корзину объявления) на объявленном окне.
INDEX_LABEL_TEMPLATE = ("Экспериментальный невзвешенный индекс Джевонса по открытым средним ценам. "
                        "Не является официальным индексом потребительских цен (ИПЦ) и не заменяет его: "
                        "нет весов потребления, {goods} в базовой корзине, средние по стране, номинальные цены.")
# Короткая пометка для поля единицы каждого расчёта: значение нельзя процитировать без неё.
INDEX_UNIT_MARK = "экспериментальный индекс, не официальный ИПЦ"


def _goods(n: int) -> str:
    """Число с согласованным словом: 1 товар, 3 товара, 25 товаров."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} товар"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} товара"
    return f"{n} товаров"


def index_label(n_base_products: int) -> str:
    """Подпись индекса для передачи, таблицы, отчёта и манифеста."""
    return INDEX_LABEL_TEMPLATE.format(goods=_goods(n_base_products))


def index_unit(base: str, base_value: int) -> str:
    return f"{INDEX_UNIT_MARK} ({base} = {base_value})"

MONTH_RE = re.compile(r"^([0-9]{4})-M?([0-9]{2})$")
BASKET_ID = "^[a-z0-9_]{1,24}$"
_TEXT = {"type": "string", "minLength": 1}
DECLARED_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["variable", "region", "index", "baskets"],
    "properties": {
        "variable": _TEXT,
        "region": _TEXT,
        # Что делать с кодом корзины, которого нет в наборе: refuse (по умолчанию) — отказ; drop — товар выпадает
        # из корзины с причиной. drop нужен объявлению, сделанному до получения файла набора.
        "absent_code": {"enum": ["refuse", "drop"]},
        # Ожидаемые названия товаров по кодам: если в наборе код назван иначе — отказ, корзина значила бы другое.
        "expected_products": {"type": "object", "additionalProperties": _TEXT},
        "index": {
            "type": "object",
            "required": ["function", "base_value", "window_start", "window_end", "base_period"],
            "properties": {"function": {"const": FUNCTION}, "base_value": {"type": "integer", "minimum": 1},
                           "window_start": _TEXT, "window_end": _TEXT, "base_period": _TEXT},
        },
        "baskets": {
            "type": "array", "minItems": 1,
            "items": {
                "type": "object", "additionalProperties": False, "required": ["id", "title", "seasonal", "codes"],
                "properties": {"id": {"type": "string", "pattern": BASKET_ID}, "title": _TEXT,
                               "seasonal": {"type": "boolean"},
                               "codes": {"type": "array", "minItems": 1, "uniqueItems": True, "items": _TEXT}},
            },
        },
    },
}
# Охват каналов продаж по переменной; для неизвестной переменной охват называется её именем.
CHANNEL_LIMIT = {
    "retail_price_stores": "цены только в магазинах",
    "retail_price_markets": "цены только на рынках",
    "retail_price_markets_and_stores": "цены на рынках и в магазинах вместе; каналы не разделены",
}
LIMITATIONS = [
    "весов потребления в источнике нет: товары корзины входят с равным весом; это не официальный ИПЦ",
    "цены средние по республике: регионального разреза нет",
    "цены номинальные: на общий рост цен не поправлены",
    "товары с пропусками выпадают из корзины на всё окно; пропуски не заполняются",
    "сезонная корзина не очищена от сезонности",
    "as_of расчётов — время получения снимка: индекс за прошлые месяцы не заявляется известным в эти месяцы",
    "индекс описывает изменение цен набора и не показывает причин изменения",
]


def parse_month(text: str, what: str) -> str:
    """Месяц вида 2022-01 или 2022-M01 -> 2022-01."""
    m = MONTH_RE.match(text)
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise DataError("D_USAGE", f"{what}: ожидается месяц вида 2022-01, получено {text!r}")
    return f"{m.group(1)}-{m.group(2)}"


def months_between(start: str, end: str) -> list[str]:
    y, m = int(start[:4]), int(start[5:])
    out = []
    while f"{y:04d}-{m:02d}" <= end:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def month_of(period: dict) -> str | None:
    """Месяц периода наблюдения, если период — ровно календарный месяц; иначе None."""
    start, end = period["start"], period["end"]
    year, month = int(start[:4]), int(start[5:7])
    last = calendar.monthrange(year, month)[1]
    if start[8:] == "01" and end == f"{start[:8]}{last:02d}":
        return start[:7]
    return None


def ranges(months: list[str]) -> list[str]:
    """Сжатая запись списка месяцев: 2021-01…2021-12, 2024-07."""
    out, run_start, prev = [], None, None
    for m in months:
        if prev is not None and months_between(prev, m) == [prev, m]:
            prev = m
            continue
        if run_start is not None:
            out.append(run_start if run_start == prev else f"{run_start}…{prev}")
        run_start = prev = m
    if run_start is not None:
        out.append(run_start if run_start == prev else f"{run_start}…{prev}")
    return out


def load_json(path: Path, what: str):
    raw = read_bytes(path, "D_INDEX")
    try:
        return json.loads(raw.decode("utf-8")), sha256_bytes(raw)
    except ValueError as exc:
        raise DataError("D_INDEX", f"{path.name}: {what} не разбирается как JSON ({exc})") from exc


def load_declared(path: Path) -> tuple[dict, str]:
    doc, sha = load_json(path, "объявление корзин")
    errors = sorted(Draft202012Validator(DECLARED_SCHEMA).iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))
    problems = [f"{path.name}: {'/'.join(map(str, e.absolute_path)) or '$'}: {e.message}" for e in errors]
    if not problems:
        ids = [b["id"] for b in doc["baskets"]]
        if len(set(ids)) != len(ids):
            problems.append(f"{path.name}: baskets: повтор идентификатора корзины")
    if problems:
        raise DataError("D_INDEX", problems)
    return doc, sha


def load_products(path: Path) -> tuple[dict[str, str], str]:
    """Таблица «код товара -> название в наблюдениях» из журнала адаптера."""
    doc, sha = load_json(path, "журнал адаптера")
    table = doc.get("products") if isinstance(doc, dict) else None
    if not isinstance(table, list) or not all(isinstance(p, dict) and isinstance(p.get("code"), str)
                                              and isinstance(p.get("product"), str) for p in table):
        raise DataError("D_INDEX", f"{path.name}: ожидается раздел products со строковыми полями code и product")
    codes = [p["code"] for p in table]
    if len(set(codes)) != len(codes):
        raise DataError("D_INDEX", f"{path.name}: products: повтор кода товара")
    return {p["code"]: p["product"] for p in table}, sha


def load_observations(path: Path) -> tuple[list[dict], str]:
    doc, sha = load_json(path, "передача наблюдений")
    issues = validate(doc)
    if issues:
        raise DataError("D_CONTRACT", limited([f"{path.name}: {i}" for i in issues]))
    return [r for r in doc["records"] if r["type"] == "observation"], sha


def build(observations: list[dict], declared: dict, products: dict[str, str], *,
          window_start: str, window_end: str, base: str) -> dict:
    """Расчёты индекса по объявленным корзинам. Возвращает записи, таблицу и отчёт о составе корзин."""
    if window_start > window_end:
        raise DataError("D_USAGE", f"окно: начало {window_start} позже конца {window_end}")
    if not window_start <= base <= window_end:
        raise DataError("D_USAGE", f"базовый месяц {base} вне окна {window_start}…{window_end}")
    window = months_between(window_start, window_end)
    variable, region = declared["variable"], declared["region"]
    base_value = declared["index"]["base_value"]

    # действующее наблюдение — то, которое не замещено ревизией; замещённые в расчёт не идут
    superseded = {o["supersedes"] for o in observations if o["supersedes"] is not None}
    series = [o for o in observations if o["id"] not in superseded
              and o["variable"] == variable and o["entity"]["region"] == region]
    problems: list[str] = []
    by_point: dict[tuple[str, str], dict] = {}
    for o in series:
        month = month_of(o["observed_period"])
        if month is None:
            problems.append(f"{o['id']}: период {o['observed_period']['start']}…{o['observed_period']['end']} "
                            "не является календарным месяцем")
            continue
        key = (o["entity"]["product"], month)
        if key in by_point:
            problems.append(f"{o['id']} и {by_point[key]['id']}: два действующих наблюдения на товар "
                            f"«{key[0]}» и месяц {month}")
            continue
        by_point[key] = o
    if not series:
        problems.append(f"нет действующих наблюдений переменной {variable!r} по региону {region!r}")

    for code, expected in sorted(declared.get("expected_products", {}).items()):
        if code in products and products[code] != expected:
            problems.append(f"код {code!r} в наборе назван «{products[code]}», в объявлении ожидалось «{expected}»: "
                            "корзина с этим кодом значила бы другое")
    drop_absent = declared.get("absent_code", "refuse") == "drop"
    in_baskets = {code for basket in declared["baskets"] for code in basket["codes"]}
    unassigned = [{"code": code, "product": name} for code, name in products.items() if code not in in_baskets]

    baskets_out, used, calculations, table = [], {}, [], []
    for basket in declared["baskets"]:
        fixed, dropped = [], []
        for code in basket["codes"]:
            product = products.get(code)
            if product is None:
                if drop_absent:
                    dropped.append({"code": code, "product": declared.get("expected_products", {}).get(code),
                                    "reason": "товара с таким кодом нет в наборе",
                                    "missing_months": len(window), "missing": ranges(window)})
                else:
                    problems.append(f"корзина {basket['id']}: кода {code!r} нет в таблице товаров")
                continue
            absent = [m for m in window if (product, m) not in by_point]
            if absent:
                dropped.append({"code": code, "product": product, "reason": "нет наблюдения в части месяцев окна",
                                "missing_months": len(absent), "missing": ranges(absent)})
                continue
            points = [by_point[(product, m)] for m in window]
            bad = [o for o in points if o["value"] is None or o["value"] <= 0]
            units = sorted({o["unit"] for o in points})
            if bad:
                problems += [f"корзина {basket['id']}: {o['id']} (код {code}, {month_of(o['observed_period'])}): значение "
                             f"{o['value']!r} не больше нуля — это не цена" for o in bad]
            if len(units) > 1:
                problems.append(f"корзина {basket['id']}: у товара с кодом {code} внутри окна меняется единица: {units}")
            if not bad and len(units) == 1:
                fixed.append({"code": code, "product": product, "unit": units[0]})
        entry = {"id": basket["id"], "title": basket["title"], "seasonal": basket["seasonal"],
                 "declared_codes": list(basket["codes"]), "declared": len(basket["codes"]),
                 "n_products": len(fixed), "products": fixed, "dropped": dropped, "calculations": 0}
        baskets_out.append(entry)
        if not fixed or problems:
            continue
        for month in window:
            inputs = []
            for item in fixed:
                current, origin = by_point[(item["product"], month)], by_point[(item["product"], base)]
                used.setdefault(current["id"], current)
                used.setdefault(origin["id"], origin)
                inputs += [current["id"], origin["id"]]
            params = {"base": base_value}
            try:
                value = calc.compute(FUNCTION, calc.VERSION, [used[i]["value"] for i in inputs], params)
            except calc.CalcError as exc:
                raise DataError("D_INDEX", f"корзина {basket['id']}, {month}: расчёт невыполним: {exc}") from exc
            record = {
                "type": "calculation",
                "id": f"calc_jevons_{basket['id']}_{month.replace('-', '')}_b{base.replace('-', '')}_"
                      f"{sha256_hex(canonical(inputs))[:8]}",
                "function": {"name": FUNCTION, "version": calc.VERSION},
                "inputs": inputs,
                "params": params,
                "as_of": max(used[i]["available_at"] for i in inputs),
                "output": {"value": value, "unit": index_unit(base, base_value)},
            }
            record["content_hash"] = content_hash(record)
            calculations.append(record)
            table.append({"month": month, "basket": basket["id"], "value": value, "n_products": len(fixed),
                          "base_month": base, "calculation_id": record["id"]})
        entry["calculations"] = len(window)

    flags = sorted({o["synthetic"] for o in used.values()})
    if len(flags) > 1:
        problems.append("среди наблюдений корзин есть и синтетические, и несинтетические")
    if problems:
        raise DataError("D_INDEX", limited(problems))
    # Передача самодостаточна (правило Q8): вместе с ревизией в неё входят замещённые ею наблюдения.
    by_id = {o["id"]: o for o in observations}
    pending = [o["supersedes"] for o in used.values() if o["supersedes"] is not None]
    while pending:
        oid = pending.pop()
        if oid not in used:
            used[oid] = by_id[oid]
            if by_id[oid]["supersedes"] is not None:
                pending.append(by_id[oid]["supersedes"])
    return {
        # наблюдения идут в том же порядке, что и во входной передаче
        "observations": [o for o in observations if o["id"] in used],
        "calculations": calculations, "table": table, "baskets": baskets_out,
        "unassigned_products": unassigned,
        # базовая корзина — первая корзина объявления; число её товаров идёт в подпись
        "label": index_label(baskets_out[0]["n_products"]),
        "limitations": [*LIMITATIONS, CHANNEL_LIMIT.get(variable, f"охват каналов продаж — как у переменной {variable}")],
        "synthetic": flags[0] if flags else None,
        "parameters": {"variable": variable, "region": region, "function": f"{FUNCTION}@{calc.VERSION}",
                       "base_value": base_value, "window_start": window_start, "window_end": window_end,
                       "base_period": base, "months": len(window)},
    }


CSV_COLUMNS = ("month", "basket", "value", "n_products", "base_month", "calculation_id", "label")


def table_csv(table: list[dict], label: str) -> bytes:
    """Таблица для интерфейса. Подпись индекса стоит в каждой строке: строку нельзя унести без неё."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for row in table:
        writer.writerow([row["month"], row["basket"], repr(row["value"]), row["n_products"], row["base_month"],
                         row["calculation_id"], label])
    return buf.getvalue().encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=f"python -m {TOOL}", allow_abbrev=False,
                                 description="Индекс Джевонса по фиксированной корзине: записи calculation и таблица.")
    ap.add_argument("observations", help="передача с наблюдениями (выход convert)")
    ap.add_argument("--declared", required=True, help="объявление: переменная, регион, окно, база, корзины (JSON)")
    ap.add_argument("--products", required=True, help="журнал адаптера с таблицей products (код -> название)")
    ap.add_argument("--window-start", help="первый месяц окна (по умолчанию из объявления)")
    ap.add_argument("--window-end", help="последний месяц окна (по умолчанию из объявления)")
    ap.add_argument("--base", help="базовый месяц (по умолчанию из объявления)")
    ap.add_argument("-o", "--out", required=True, help="передача: расчёты и наблюдения, на которые они ссылаются")
    ap.add_argument("--csv", help="плоская таблица значений индекса")
    ap.add_argument("--report", help="отчёт о составе корзин JSON")
    a = ap.parse_args(argv)

    declared_path, products_path, obs_path, out = Path(a.declared), Path(a.products), Path(a.observations), Path(a.out)
    declared, declared_sha = load_declared(declared_path)
    products, products_sha = load_products(products_path)
    observations, obs_sha = load_observations(obs_path)
    idx = declared["index"]
    result = build(observations, declared, products,
                   window_start=parse_month(a.window_start or idx["window_start"], "начало окна"),
                   window_end=parse_month(a.window_end or idx["window_end"], "конец окна"),
                   base=parse_month(a.base or idx["base_period"], "базовый месяц"))
    refuse_synthetic_handoff(out, bool(result["synthetic"]))

    p = result["parameters"]
    note = (f"{result['label']} {TOOL}: расчётов {len(result['calculations'])}; "
            f"наблюдений {len(result['observations'])}; {p['function']}; окно {p['window_start']}…{p['window_end']}; "
            f"база {p['base_period']} = {p['base_value']}; наблюдения {obs_sha}; объявление {declared_sha}")
    doc = {"schema_version": SCHEMA_VERSION, "stream": "w1", "direction": "out", "note": note,
           "records": result["observations"] + result["calculations"]}
    issues = validate(doc)
    if issues:
        raise DataError("D_CONTRACT", limited([str(i) for i in issues]))
    handoff_bytes = dump_json(doc)
    write_output(out, handoff_bytes)
    report = {
        "tool": TOOL,
        "inputs": {"observations": {"file": obs_path.name, "sha256": obs_sha},
                   "declared": {"file": declared_path.name, "sha256": declared_sha},
                   "products": {"file": products_path.name, "sha256": products_sha}},
        "label": result["label"],
        "parameters": p,
        "synthetic": result["synthetic"],
        "counts": {"baskets": len(result["baskets"]), "calculations": len(result["calculations"]),
                   "observations_referenced": len(result["observations"])},
        "baskets": result["baskets"],
        "unassigned_products": result["unassigned_products"],
        "limitations": result["limitations"],
        "outputs": {"handoff": {"file": out.name, "bytes": len(handoff_bytes), "sha256": sha256_bytes(handoff_bytes)}},
    }
    if a.csv:
        data = table_csv(result["table"], result["label"])
        write_output(Path(a.csv), data)
        report["outputs"]["csv"] = {"file": Path(a.csv).name, "bytes": len(data), "sha256": sha256_bytes(data),
                                    "rows": len(result["table"])}
    if a.report:
        write_output(Path(a.report), dump_json(report))
    print(f"расчётов: {len(result['calculations'])}; наблюдений в передаче: {len(result['observations'])}; "
          + "; ".join(f"{b['id']}: {b['n_products']} из {b['declared']}" for b in result["baskets"])
          + f"; файл: {out.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
