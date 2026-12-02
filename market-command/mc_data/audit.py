"""Аудит данных плоского файла: что есть, чего нет, где ряд ведёт себя необычно. Только факты.

    python -m mc_data.audit <плоский файл> [--journal <журнал адаптера.json>] [--declared <объявление.json>]
        [--jump-ratio K] [--gross-jump-ratio K] [--repeat-run N] [--completeness-only] -o <аудит.json> [--md <аудит.md>]

Что считается:
  - сетка периодов — все периоды, встречающиеся в файле; ряд — товар, регион, переменная;
  - отсутствующие точки по рядам и по периодам: до первого значения ряда, внутри ряда, после последнего;
  - единицы, дубли, смена единицы внутри ряда;
  - алфавиты в ключах и названиях — из журнала адаптера;
  - скачки между соседними периодами выше объявленного порога; пары через пропуск перечислены отдельно;
  - подозрительные места по объявленным правилам: скачок и немедленный возврат, грубый скачок, повтор значения.

Пороги объявляются до расчёта: параметрами или разделом audit файла объявления. Без порога запуск невозможен.
С --completeness-only считается только полнота (точки, пропуски, единицы, алфавиты): скачки, возвраты и повторы
не считаются и в отчёт не попадают. Этот режим — для набора, ряды которого нельзя просматривать до заморозки
процедуры скрининга.
Процентное изменение считает функция реестра pct_change. Аудит ничего не исправляет и причин не называет.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

from mc_contracts import calc

from .common import DataError, dump_json, read_bytes, run, sha256_bytes, write_output
from .index import month_of
from .quality import analyse
from .tidy import Row, limited, read_tidy

TOOL = "mc_data.audit"
RATIO_RE = re.compile(r"^[0-9]+(\.[0-9]+)?$")
DEFINITIONS = {
    "jump": "значение соседнего периода больше предыдущего более чем в jump_ratio раз или меньше более чем в jump_ratio раз",
    "gross_jump": "то же с порогом gross_jump_ratio",
    "spike_and_return": "два скачка подряд в противоположные стороны в одном ряду, оба выше jump_ratio",
    "repeat": "одно и то же значение в repeat_run и более периодах подряд",
    "absent": "период сетки, в котором у ряда нет строки; сетка — все периоды, встречающиеся в файле",
}


def label(period: tuple[str, str]) -> str:
    return month_of({"start": period[0], "end": period[1]}) or f"{period[0]}…{period[1]}"


def _runs(indexes: list[int]) -> list[tuple[int, int]]:
    """Отрезки подряд идущих номеров: [3, 4, 5, 9] -> [(3, 5), (9, 9)]."""
    out: list[tuple[int, int]] = []
    for i in indexes:
        if out and out[-1][1] == i - 1:
            out[-1] = (out[-1][0], i)
        else:
            out.append((i, i))
    return out


def _span(grid_labels: list[str], run: tuple[int, int]) -> dict:
    return {"from": grid_labels[run[0]], "to": grid_labels[run[1]], "periods": run[1] - run[0] + 1}


NOT_COMPUTED = {"status": "not_computed",
                "reason": "режим полноты: динамика цен набора не просматривается до заморозки процедуры скрининга"}


def audit(rows: list[Row], *, jump_ratio: str, gross_jump_ratio: str, repeat_run: int,
          journal: dict | None = None, declared: dict | None = None, price_dynamics: bool = True) -> dict:
    k, k_gross = Decimal(jump_ratio), Decimal(gross_jump_ratio)
    base = analyse(rows)
    if base["irregular"]:
        raise DataError("D_AUDIT", "периоды внутри ряда перекрываются: сначала разберите python -m mc_data.quality")
    grid = sorted({r.period for r in rows})
    grid_labels = [label(p) for p in grid]
    position = {p: i for i, p in enumerate(grid)}
    # месяцы, которых нет ни в одном ряду, видны только по календарю; для немесячной сетки проверка не делается
    monthly = all(month_of({"start": p[0], "end": p[1]}) for p in grid)
    grid_holes = ([{"after": label(a), "before": label(b)} for a, b in pairwise(grid) if label(b) != _next_month(label(a))]
                  if monthly else None)

    if journal is not None and not (isinstance(journal, dict) and isinstance(journal.get("products"), list)
                                    and isinstance(journal.get("missing"), list) and isinstance(journal.get("findings"), list)
                                    and isinstance(journal.get("counts"), dict) and "rows" in journal["counts"]):
        raise DataError("D_AUDIT", "журнал адаптера: ожидаются разделы products, missing, findings и counts.rows")
    code_of = {p["product"]: p["code"] for p in journal["products"]} if journal else {}
    seasonal_codes = None
    if declared is not None:
        seasonal_codes = {c for b in declared["baskets"] if b["seasonal"] for c in b["codes"]}

    by_series: dict[tuple, list[Row]] = {}
    for r in rows:
        by_series.setdefault(r.series, []).append(r)

    series_out, jumps, across_gaps, spikes, repeats = [], [], [], [], []
    absent_by_period: dict[int, list[str]] = {}
    totals = {"leading": 0, "internal": 0, "trailing": 0}
    for key in by_series:                                   # порядок рядов — как в плоском файле
        product, region, variable = key
        ordered = sorted(by_series[key], key=lambda r: (r.period, r.line))
        one_per_period = {r.period: r for r in ordered}
        present = sorted(position[p] for p in one_per_period)
        first, last = present[0], present[-1]
        absent = [i for i in range(len(grid)) if grid[i] not in one_per_period]
        leading = [i for i in absent if i < first]
        internal = [i for i in absent if first < i < last]
        trailing = [i for i in absent if i > last]
        totals["leading"] += len(leading)
        totals["internal"] += len(internal)
        totals["trailing"] += len(trailing)
        code = code_of.get(product)
        ident = {"code": code, "product": product, "region": region, "variable": variable}
        for i in absent:
            absent_by_period.setdefault(i, []).append(code if code is not None else product)
        seasonal = None if seasonal_codes is None or code is None else code in seasonal_codes
        series_out.append({
            **ident, "seasonal": seasonal, "units": sorted({r.unit for r in ordered}), "points": len(ordered),
            "first": grid_labels[first], "last": grid_labels[last], "absent": len(absent),
            "leading_absent": len(leading), "trailing_absent": len(trailing),
            "internal_gaps": [_span(grid_labels, run) for run in _runs(internal)],
            "absent_periods": [_span(grid_labels, run) for run in _runs(absent)],
        })

        if not price_dynamics:
            continue
        # скачки: только там, где на период одна строка; дубли перечисляет раздел duplicates
        rows_in_period = Counter(r.period for r in ordered)
        singles = [(position[p], r) for p, r in sorted(one_per_period.items()) if rows_in_period[p] == 1]
        steps = []
        for (i0, a), (i1, b) in pairwise(singles):
            x, y = a.decimal, b.decimal
            if x <= 0 or y <= 0 or a.unit != b.unit:
                steps.append(None)
                continue
            direction = "rise" if y > x * k else "fall" if y * k < x else None
            gross = y > x * k_gross or y * k_gross < x
            entry = None
            if direction:
                entry = {**ident, "seasonal": seasonal, "previous_period": grid_labels[i0], "period": grid_labels[i1],
                         "previous_value": a.value, "value": b.value, "direction": direction,
                         "pct_change": calc.compute("pct_change", calc.VERSION, [b.value, a.value], {}),
                         "gross": gross, "line": b.line}
                (jumps if i1 == i0 + 1 else across_gaps).append(entry)
            steps.append((direction, entry) if i1 == i0 + 1 else None)
        for s0, s1 in pairwise(steps):
            if s0 and s1 and s0[0] and s1[0] and s0[0] != s1[0]:
                spikes.append({**ident, "period": s0[1]["period"], "previous_value": s0[1]["previous_value"],
                               "value": s0[1]["value"], "next_value": s1[1]["value"], "direction": s0[0],
                               "line": s0[1]["line"]})
        run_start = 0
        for j in range(1, len(singles) + 1):
            same = (j < len(singles) and singles[j][1].decimal == singles[run_start][1].decimal
                    and singles[j][0] == singles[j - 1][0] + 1)
            if not same:
                if j - run_start >= repeat_run:
                    repeats.append({**ident, "value": singles[run_start][1].value, "periods": j - run_start,
                                    "from": grid_labels[singles[run_start][0]], "to": grid_labels[singles[j - 1][0]]})
                run_start = j

    absent_cells = sum(totals.values())
    consistency = None
    if journal is not None:
        declared_missing = sorted((m["code"], m["period"]) for m in journal["missing"])
        found = sorted((c, grid_labels[i]) for i, codes in absent_by_period.items() for c in codes)
        consistency = {"journal_missing": len(declared_missing), "absent_cells": len(found),
                       "journal_rows": journal["counts"]["rows"], "flat_file_rows": len(rows),
                       "match": declared_missing == found and journal["counts"]["rows"] == len(rows)}
        if not consistency["match"]:
            raise DataError("D_AUDIT", limited(
                [f"журнал адаптера и плоский файл расходятся: строк в журнале {journal['counts']['rows']}, в файле {len(rows)}"]
                + [f"пропуск только в журнале: {c} {p}" for c, p in sorted(set(declared_missing) - set(found))]
                + [f"пропуск только в плоском файле: {c} {p}" for c, p in sorted(set(found) - set(declared_missing))]))

    def by_class(items):
        return {"nonseasonal": sum(1 for j in items if j["seasonal"] is False),
                "seasonal": sum(1 for j in items if j["seasonal"] is True),
                "unclassified": sum(1 for j in items if j["seasonal"] is None)}

    jumps_by_series: dict[tuple, dict] = {}
    for j in jumps:
        entry = jumps_by_series.setdefault((j["product"], j["region"], j["variable"]),
                                           {"code": j["code"], "product": j["product"], "region": j["region"],
                                            "seasonal": j["seasonal"], "jumps": 0, "gross": 0})
        entry["jumps"] += 1
        entry["gross"] += j["gross"]
    first_groups: dict[str, list[str]] = {}
    for s in series_out:
        first_groups.setdefault(s["first"], []).append(s["code"] if s["code"] is not None else s["product"])
    units: dict[str, list[str]] = {}
    for s in series_out:
        for u in s["units"]:
            units.setdefault(u, []).append(s["code"] if s["code"] is not None else s["product"])
    findings = journal["findings"] if journal else []
    cyr = [f for f in findings if f["kind"] == "cyrillic_letter_in_period_key"]
    dynamics = ({"jumps": len(jumps), "gross_jumps": sum(1 for j in jumps if j["gross"]),
                 "jump_pairs_across_gaps": len(across_gaps), "spike_and_return": len(spikes), "repeats": len(repeats)}
                if price_dynamics else
                {"jumps": None, "gross_jumps": None, "jump_pairs_across_gaps": None, "spike_and_return": None, "repeats": None})
    return {
        "mode": "full" if price_dynamics else "completeness_only",
        "thresholds": {"jump_ratio": jump_ratio, "gross_jump_ratio": gross_jump_ratio, "repeat_run": repeat_run,
                       "definitions": DEFINITIONS, "pct_change": f"pct_change@{calc.VERSION}",
                       "applied": price_dynamics},
        "grid": {"periods": len(grid), "first": grid_labels[0], "last": grid_labels[-1],
                 "months_missing_in_every_series": grid_holes},
        "counts": {
            "series": len(series_out), "points": len(rows), "grid_cells": len(series_out) * len(grid),
            "absent_cells": absent_cells, "absent_leading": totals["leading"], "absent_internal": totals["internal"],
            "absent_trailing": totals["trailing"],
            "series_complete": sum(1 for s in series_out if s["absent"] == 0),
            "series_with_absent": sum(1 for s in series_out if s["absent"] > 0),
            "duplicates": len(base["duplicates"]), "unit_changes": len(base["unit_changes"]), **dynamics,
        },
        "journal_consistency": consistency,
        "first_observation": [{"first": f, "series": len(c), "codes": c} for f, c in sorted(first_groups.items())],
        "series": series_out,
        "absent_by_period": [{"period": grid_labels[i], "series_absent": len(c), "codes": c}
                             for i, c in sorted(absent_by_period.items())],
        "units": {
            "by_unit": [{"unit": u, "series": len(c), "codes": c} for u, c in sorted(units.items())],
            "unit_changes_within_series": base["unit_changes"],
            "unit_in_name_differs_from_metadata": [f for f in findings if f["kind"] == "unit_in_name_differs_from_metadata"],
        },
        "alphabets": {
            "cyrillic_letter_in_period_keys": {"keys": [f["key"] for f in cyr], "count": len(cyr),
                                               "places": sum(f["places"] for f in cyr)},
            "mixed_script_words": [f for f in findings if f["kind"] == "mixed_script_word"],
            "other_findings": [f for f in findings if f["kind"] in ("code_width_inconsistent",
                                                                     "period_keys_differ_between_items")],
        } if journal else None,
        # в режиме полноты значения в отчёт не попадают: дубли только считаются
        "duplicates": base["duplicates"] if price_dynamics else [],
        "jumps": {"by_class": by_class(jumps), "gross_by_class": by_class([j for j in jumps if j["gross"]]),
                  "by_series": sorted(jumps_by_series.values(), key=lambda e: (-e["jumps"], e["product"])),
                  "findings": jumps, "pairs_across_gaps": across_gaps} if price_dynamics else NOT_COMPUTED,
        "suspicious": ({"spike_and_return": spikes, "gross_jumps": [j for j in jumps if j["gross"]], "repeats": repeats}
                       if price_dynamics else NOT_COMPUTED),
    }


def _next_month(month: str) -> str:
    y, m = int(month[:4]), int(month[5:])
    return f"{y:04d}-{m + 1:02d}" if m < 12 else f"{y + 1:04d}-01"


def render_md(report: dict) -> str:
    """Короткая сводка аудита для чтения. Все числа взяты из отчёта JSON."""
    c, g, t = report["counts"], report["grid"], report["thresholds"]
    lines = [
        "# Аудит данных",
        "",
        f"Сформировано командой `python -m {TOOL}` из файла `{report['input']['file']}` "
        f"(`{report['input']['sha256']}`). Только факты из файла; причин изменения цен здесь нет.",
        "",
        "## Объём",
        "",
        f"- Рядов: {c['series']}. Точек (значений): {c['points']}.",
        f"- Сетка периодов: {g['periods']}, от {g['first']} до {g['last']}. Ячеек сетки: {c['grid_cells']}.",
        f"- Отсутствует точек: {c['absent_cells']} — до первого значения ряда {c['absent_leading']}, "
        f"внутри ряда {c['absent_internal']}, после последнего значения {c['absent_trailing']}.",
        f"- Рядов без пропусков: {c['series_complete']}; с пропусками: {c['series_with_absent']}.",
        f"- Дублей точек: {c['duplicates']}. Смен единицы внутри ряда: {c['unit_changes']}.",
        "",
        "## Первый месяц наблюдения",
        "",
        "| Первый период | Рядов | Коды |",
        "| --- | --- | --- |",
    ]
    lines += [f"| {f['first']} | {f['series']} | {', '.join(f['codes'])} |" for f in report["first_observation"]]
    lines += ["", "## Ряды с пропусками", "", "| Код | Товар | Точек | Отсутствует | Где |", "| --- | --- | --- | --- | --- |"]
    for s in report["series"]:
        if s["absent"]:
            where = "; ".join(a["from"] if a["periods"] == 1 else f"{a['from']}…{a['to']}" for a in s["absent_periods"])
            lines.append(f"| {s['code'] or ''} | {s['product']} | {s['points']} | {s['absent']} | {where} |")
    lines += ["", "## Единицы", ""]
    lines += [f"- `{u['unit']}`: рядов {u['series']} ({', '.join(u['codes'])})." for u in report["units"]["by_unit"]]
    differs = report["units"]["unit_in_name_differs_from_metadata"]
    if differs:
        lines.append(f"- Единица в названии товара расходится с единицей набора в метаданных: {len(differs)} "
                     f"({', '.join(f['code'] for f in differs)}).")
    if report["alphabets"]:
        a = report["alphabets"]
        lines += ["", "## Алфавиты", "",
                  f"- Ключей периодов с кириллической буквой вместо латинской: {a['cyrillic_letter_in_period_keys']['count']}"
                  f" (мест в файле: {a['cyrillic_letter_in_period_keys']['places']})"
                  + (f": {a['cyrillic_letter_in_period_keys']['keys'][0]} … {a['cyrillic_letter_in_period_keys']['keys'][-1]}."
                     if a['cyrillic_letter_in_period_keys']['keys'] else "."),
                  f"- Слов со смешением латиницы и кириллицы в названиях и метаданных: {len(a['mixed_script_words'])}"
                  + (" (" + ", ".join(f"`{w['word']}`" for w in a["mixed_script_words"]) + ")." if a["mixed_script_words"] else ".")]
    j = report["jumps"]
    if report["mode"] != "full":
        lines += ["", "## Динамика цен", "",
                  "Не считалась: " + j["reason"] + ". Скачки, возвраты и повторы значений в этом отчёте отсутствуют.", ""]
        return "\n".join(lines)
    lines += [
        "", "## Скачки между соседними периодами", "",
        f"Порог объявлен до расчёта: изменение более чем в {t['jump_ratio']} раза в любую сторону; "
        f"грубый скачок — более чем в {t['gross_jump_ratio']} раза.",
        "",
        f"- Скачков: {c['jumps']} — несезонные ряды {j['by_class']['nonseasonal']}, сезонные {j['by_class']['seasonal']}"
        + (f", без класса {j['by_class']['unclassified']}" if j['by_class']['unclassified'] else "") + ".",
        f"- Грубых скачков: {c['gross_jumps']}. Пар через пропуск (в счёт не входят): {c['jump_pairs_across_gaps']}.",
        f"- Скачок с немедленным возвратом: {c['spike_and_return']}. "
        f"Повторов значения {t['repeat_run']} и более периодов подряд: {c['repeats']}.",
        "", "| Код | Товар | Скачков | Из них грубых |", "| --- | --- | --- | --- |",
    ]
    lines += [f"| {e['code'] or ''} | {e['product']} | {e['jumps']} | {e['gross']} |" for e in j["by_series"]]
    lines += ["", "Полные перечни — в отчёте JSON рядом с этим файлом.", ""]
    return "\n".join(lines)


def _ratio(text: str | None, name: str, minimum: str) -> str:
    if text is None or not RATIO_RE.match(text) or Decimal(text) <= Decimal(minimum):
        raise DataError("D_USAGE", f"{name}: порог не объявлен или не является десятичным числом больше {minimum}")
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=f"python -m {TOOL}", allow_abbrev=False,
                                 description="Аудит данных плоского файла. Только факты; ничего не исправляет.")
    ap.add_argument("tidy", help="плоский файл (mc_data/TIDY.md)")
    ap.add_argument("--journal", help="журнал адаптера: коды товаров, пропуски, находки")
    ap.add_argument("--declared", help="объявление: пороги аудита и сезонные корзины")
    ap.add_argument("--jump-ratio", help="порог скачка между соседними периодами, раз (больше 1)")
    ap.add_argument("--gross-jump-ratio", help="порог грубого скачка, раз")
    ap.add_argument("--repeat-run", type=int, help="сколько одинаковых значений подряд считать повтором")
    ap.add_argument("--completeness-only", action="store_true",
                    help="только полнота: скачки, возвраты и повторы не считать (набор не просматривается до заморозки)")
    ap.add_argument("-o", "--out", required=True, help="отчёт JSON")
    ap.add_argument("--md", help="короткая сводка Markdown")
    a = ap.parse_args(argv)

    inputs: dict = {}

    def load(path: str | None, what: str):
        if path is None:
            return None
        raw = read_bytes(Path(path), "D_AUDIT")
        inputs[what] = {"file": Path(path).name, "sha256": sha256_bytes(raw)}
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise DataError("D_AUDIT", f"{Path(path).name}: не разбирается как JSON ({exc})") from exc

    journal, declared = load(a.journal, "journal"), load(a.declared, "declared")
    declared_audit = (declared or {}).get("audit", {})
    jump = _ratio(a.jump_ratio or declared_audit.get("jump_ratio"), "--jump-ratio", "1")
    gross = _ratio(a.gross_jump_ratio or declared_audit.get("gross_jump_ratio"), "--gross-jump-ratio", jump)
    repeat = a.repeat_run if a.repeat_run is not None else declared_audit.get("repeat_run")
    if not isinstance(repeat, int) or repeat < 2:
        raise DataError("D_USAGE", "--repeat-run: порог не объявлен или меньше 2")

    path = Path(a.tidy)
    rows = read_tidy(path)
    report = {
        "tool": TOOL,
        "input": {"file": path.name, "sha256": sha256_bytes(read_bytes(path, "D_TIDY")), "rows": len(rows), **inputs},
        "input_modified": False,
        **audit(rows, jump_ratio=jump, gross_jump_ratio=gross, repeat_run=repeat, journal=journal, declared=declared,
                price_dynamics=not a.completeness_only),
    }
    write_output(Path(a.out), dump_json(report))
    if a.md:
        write_output(Path(a.md), render_md(report).encode("utf-8"))
    c = report["counts"]
    jumps = "не считались" if c["jumps"] is None else c["jumps"]
    print(f"рядов: {c['series']}; точек: {c['points']}; отсутствует: {c['absent_cells']}; скачков: {jumps}; "
          f"отчёт: {Path(a.out).name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
