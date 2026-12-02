"""Пересчёт индекса с нуля из наблюдений и сверка с сохранённой передачей — по каждому значению.

    python -m mc_data.index_recalc --observations handoffs/w1/siat_1329_observations.json \
        --index handoffs/w1/siat_1329_index.json --declared mc_data/declared/siat_1329.json \
        --products evidence/w1/adapter_journal_1329.json -o evidence/w1/index_recalc.json

Это вторая реализация, а не повторный запуск mc_data.index: модуль расчёта индекса и функция реестра
jevons_index здесь не вызываются. Отдельно сделано всё, от чего зависит число:
  - действующие наблюдения, календарные месяцы окна, фиксированная корзина (товар входит, если у него есть
    наблюдение в каждом месяце окна) — своим кодом;
  - арифметика — десятичная, 50 значащих цифр: 100 · exp(среднее ln(p_t / p_базы)). В передаче значения получены
    иначе: дробями и одним возведением в степень в числах с плавающей точкой.
Из mc_data.index берётся только текст подписи индекса (он один на проект).

Что сверяется: набор «корзина, месяц» (ожидается и есть в передаче), входы каждого расчёта (те же наблюдения
в том же порядке), значение (относительное расхождение не больше объявленного допуска), число товаров, единица
с пометкой «не ИПЦ», подпись в примечании передачи; наблюдения внутри передачи индекса — те же записи, что
в передаче наблюдений.

Код возврата 0 — все значения совпали в пределах допуска и расхождений состава нет; 1 — есть расхождения;
2 — входы не читаются или не согласованы.
"""
from __future__ import annotations

import argparse
import calendar
import json
from decimal import Decimal, getcontext
from pathlib import Path

from .common import DataError, dump_json, read_bytes, run, sha256_bytes, write_output
from .index import index_label, index_unit

TOOL = "mc_data.index_recalc"
PRECISION = 50
# Допуск сравнения — тот же, что у контрактов при сверке заявленного и пересчитанного значения.
TOLERANCE_TEXT = "1e-9"
TOLERANCE = Decimal(TOLERANCE_TEXT)
METHOD = ("фиксированная корзина и окно определены заново по наблюдениям; значение = base · exp(среднее "
          f"ln(p_t / p_базы)) в десятичной арифметике, {PRECISION} значащих цифр; mc_data.index и jevons_index не вызываются")


def _load(path: Path, what: str):
    raw = read_bytes(path, "D_RECALC")
    try:
        return json.loads(raw.decode("utf-8"), parse_float=Decimal), sha256_bytes(raw)
    except ValueError as exc:
        raise DataError("D_RECALC", f"{path.name}: {what} не разбирается как JSON ({exc})") from exc


def _months(start: str, end: str) -> list[str]:
    first, last = int(start[:4]) * 12 + int(start[5:7]) - 1, int(end[:4]) * 12 + int(end[5:7]) - 1
    return [f"{k // 12:04d}-{k % 12 + 1:02d}" for k in range(first, last + 1)]


def _month(period: dict) -> str | None:
    start, end = period["start"], period["end"]
    last = calendar.monthrange(int(start[:4]), int(start[5:7]))[1]
    return start[:7] if start[8:] == "01" and end == f"{start[:7]}-{last:02d}" else None


def recalc(observations: list[dict], stored: dict, declared: dict, products: dict[str, str]) -> dict:
    getcontext().prec = PRECISION
    idx = declared["index"]
    base, base_value = idx["base_period"], idx["base_value"]
    window = _months(idx["window_start"], idx["window_end"])
    if base not in window:
        raise DataError("D_RECALC", f"базовый месяц {base} вне окна {window[0]}…{window[-1]}")

    superseded = {o["supersedes"] for o in observations if o["supersedes"] is not None}
    points: dict[tuple[str, str], dict] = {}
    for o in observations:
        if o["id"] in superseded or o["variable"] != declared["variable"] or o["entity"]["region"] != declared["region"]:
            continue
        month = _month(o["observed_period"])
        if month is None:
            raise DataError("D_RECALC", f"{o['id']}: период наблюдения не является календарным месяцем")
        key = (o["entity"]["product"], month)
        if key in points:
            raise DataError("D_RECALC", f"{o['id']} и {points[key]['id']}: два действующих наблюдения на одну точку ряда")
        points[key] = o

    stored_obs = {r["id"]: r for r in stored["records"] if r["type"] == "observation"}
    stored_calc = {r["id"]: r for r in stored["records"] if r["type"] == "calculation"}
    source_obs = {o["id"]: o for o in observations}
    foreign = sorted(i for i, r in stored_obs.items() if source_obs.get(i) != r)

    baskets, mismatches, seen = [], [], set()
    matched = expected = 0
    worst = Decimal(0)
    worst_at = None
    drop_absent = declared.get("absent_code", "refuse") == "drop"
    for basket in declared["baskets"]:
        fixed = []
        for code in basket["codes"]:
            name = products.get(code)
            if name is None:
                if drop_absent:
                    continue
                raise DataError("D_RECALC", f"корзина {basket['id']}: кода {code!r} нет в таблице товаров")
            if all((name, m) in points for m in window):
                fixed.append(name)
        entry = {"id": basket["id"], "n_products": len(fixed), "values_expected": len(window) if fixed else 0,
                 "matched": 0, "max_rel_diff": None}
        basket_worst = Decimal(0)
        for month in window if fixed else []:
            expected += 1
            log_sum, inputs = Decimal(0), []
            for name in fixed:
                now, origin = points[(name, month)], points[(name, base)]
                if now["value"] <= 0 or origin["value"] <= 0:
                    raise DataError("D_RECALC", f"корзина {basket['id']}, {month}: значение не больше нуля у товара «{name}»")
                log_sum += (Decimal(now["value"]) / Decimal(origin["value"])).ln()
                inputs += [now["id"], origin["id"]]
            value = Decimal(base_value) * (log_sum / len(fixed)).exp()
            prefix = f"calc_jevons_{basket['id']}_{month.replace('-', '')}_b{base.replace('-', '')}_"
            found = [c for cid, c in stored_calc.items() if cid.startswith(prefix)]
            where = {"basket": basket["id"], "month": month}
            if len(found) != 1:
                mismatches.append({**where, "kind": "нет расчёта в передаче" if not found else "несколько расчётов в передаче"})
                continue
            calc = found[0]
            seen.add(calc["id"])
            rel = abs(Decimal(calc["output"]["value"]) - value) / value
            if rel > basket_worst:
                basket_worst = rel
            if rel > worst:
                worst, worst_at = rel, where
            problems = []
            if calc["inputs"] != inputs:
                problems.append("входы расчёта не те наблюдения или не в том порядке")
            if rel > TOLERANCE:
                problems.append("значение расходится больше допуска")
            if calc["output"]["unit"] != index_unit(base, base_value):
                problems.append("единица расчёта без пометки индекса")
            if calc["function"]["name"] != idx["function"] or calc["params"] != {"base": base_value}:
                problems.append("функция или параметры расчёта не те, что объявлены")
            if problems:
                mismatches.append({**where, "kind": "; ".join(problems), "stored": str(calc["output"]["value"]),
                                   "recomputed": f"{value:.15f}", "rel_diff": f"{rel:.3e}"})
            else:
                matched += 1
                entry["matched"] += 1
        entry["max_rel_diff"] = f"{basket_worst:.3e}" if fixed else None
        baskets.append(entry)

    extra = sorted(set(stored_calc) - seen)
    label = index_label(baskets[0]["n_products"])
    return {
        "method": METHOD,
        "tolerance": TOLERANCE_TEXT,
        "window": {"start": window[0], "end": window[-1], "months": len(window), "base": base, "base_value": base_value},
        "values_expected": expected,
        "values_in_handoff": len(stored_calc),
        "values_matched": matched,
        "values_mismatched": len(mismatches),
        "calculations_not_expected": len(extra),
        "max_rel_diff": f"{worst:.3e}",
        "max_rel_diff_at": worst_at,
        "observations_in_handoff": len(stored_obs),
        "observations_differ_from_source": len(foreign),
        "label": {"expected": label, "in_note": label in stored.get("note", "")},
        "baskets": baskets,
        "mismatches": mismatches,
        "calculations_not_expected_ids": extra,
        "observations_differ_from_source_ids": foreign,
        "all_matched": (not mismatches and not extra and not foreign and matched == expected == len(stored_calc)
                        and label in stored.get("note", "")),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=f"python -m {TOOL}", allow_abbrev=False,
                                 description="Пересчёт индекса из наблюдений и сверка с сохранённой передачей.")
    ap.add_argument("--observations", required=True, help="передача с наблюдениями")
    ap.add_argument("--index", required=True, help="сохранённая передача индекса")
    ap.add_argument("--declared", required=True, help="объявление: окно, база, корзины")
    ap.add_argument("--products", required=True, help="журнал адаптера с таблицей products")
    ap.add_argument("-o", "--out", required=True, help="отчёт сверки JSON")
    a = ap.parse_args(argv)

    files = {name: Path(getattr(a, name)) for name in ("observations", "index", "declared", "products")}
    docs = {name: _load(path, name) for name, path in files.items()}
    journal = docs["products"][0]
    try:
        products = {p["code"]: p["product"] for p in journal["products"]}
        observations = [r for r in docs["observations"][0]["records"] if r["type"] == "observation"]
        report = recalc(observations, docs["index"][0], docs["declared"][0], products)
    except (KeyError, TypeError) as exc:
        raise DataError("D_RECALC", f"входной файл не той формы: {type(exc).__name__}: {exc}") from exc
    out = {"tool": TOOL,
           "inputs": {name: {"file": files[name].name, "sha256": docs[name][1]} for name in files},
           **report}
    write_output(Path(a.out), dump_json(out))
    print(f"значений ожидалось: {report['values_expected']}; в передаче: {report['values_in_handoff']}; "
          f"совпало: {report['values_matched']}; расхождений: {report['values_mismatched']}; "
          f"наибольшее относительное расхождение: {report['max_rel_diff']}; отчёт: {Path(a.out).name}")
    return 0 if report["all_matched"] else 1


if __name__ == "__main__":
    raise SystemExit(run(main))
