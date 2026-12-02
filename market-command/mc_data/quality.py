"""Отчёт о качестве плоского файла.

    python -m mc_data.quality <плоский файл> [--step-days N] [--outlier-rule step_ratio:K] [-o <отчёт.json>]

Ряд — товар, регион, переменная. Отчёт перечисляет:
  gaps              пропуски периодов внутри ряда;
  irregular         периоды, нарушающие шаг ряда (перекрытие или слишком короткий шаг);
  absent_elsewhere  периоды, которые есть у другого региона того же товара и переменной, но не у этого ряда;
  duplicates        несколько строк на одну точку ряда (identical — значения совпадают, conflicting — различаются);
  unit_changes      смена единицы внутри ряда;
  outliers          выбросы — только по правилу, объявленному параметром; без правила проверка не выполняется
                    и это записано в отчёте.

Правило пропусков объявляется явно и записывается в отчёт:
  contiguous (по умолчанию)  следующий период должен начинаться на следующий день после конца предыдущего;
  --step-days N              начала соседних периодов должны отстоять на N дней (для рядов с датой-точкой).
Правило выбросов step_ratio:K (K > 1): значение отмечается, если оно больше предыдущего значения ряда более
чем в K раз или меньше более чем в K раз. Пары, к которым правило неприменимо, перечисляются отдельно.

Отчёт ничего не исправляет и входной файл не изменяет: исправление — отдельная ревизия наблюдения с причиной.
"""
from __future__ import annotations

import argparse
import re
from datetime import timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

from .common import DataError, dump_json, emit, read_bytes, run, sha256_bytes, to_date
from .tidy import Row, read_tidy, series_dict

OUTLIER_RE = re.compile(r"^step_ratio:([0-9]+(?:\.[0-9]+)?)$")
GAP_RULES = {
    "contiguous": "следующий период начинается на следующий день после конца предыдущего",
    "step_days": "начала соседних периодов отстоят на заданное число дней",
}
OUTLIER_RULE = ("значение больше предыдущего значения ряда более чем в K раз или меньше более чем в K раз; "
                "сравниваются соседние имеющиеся периоды с одной строкой, одной единицей и положительными значениями")


def _period(p: tuple[str, str]) -> dict:
    return {"start": p[0], "end": p[1]}


def _row(r: Row) -> dict:
    return {"line": r.line, "value": r.value, "unit": r.unit,
            "source_file": r.source_file, "source_locator": r.source_locator}


def _step_findings(prev: tuple[str, str], cur: tuple[str, str], step_days: int | None,
                   uniform_length: int | None) -> tuple[dict | None, dict | None]:
    """Пропуск и нарушение шага между двумя соседними имеющимися периодами ряда."""
    cur_start = to_date(cur[0])
    if step_days is None:
        expected = to_date(prev[1]) + timedelta(days=1)
        if cur_start < expected:
            return None, {"kind": "overlap", "previous_period": _period(prev), "period": _period(cur)}
        unit_days = uniform_length
    else:
        expected = to_date(prev[0]) + timedelta(days=step_days)
        if cur_start < expected:
            return None, {"kind": "short_step", "previous_period": _period(prev), "period": _period(cur)}
        unit_days = step_days
    missing_days = (cur_start - expected).days
    if missing_days == 0:
        return None, None
    whole = unit_days is not None and missing_days % unit_days == 0
    return {
        "after_period": _period(prev), "before_period": _period(cur),
        "missing_from": expected.isoformat(), "missing_to": (cur_start - timedelta(days=1)).isoformat(),
        "missing_days": missing_days,
        # число пропущенных периодов известно, только если пропуск кратен длине периода (шагу) ряда
        "missing_periods": missing_days // unit_days if whole else None,
    }, None


def analyse(rows: list[Row], *, step_days: int | None = None, outlier_k: str | None = None) -> dict:
    """Находки по рядам. outlier_k — порог K правила step_ratio текстом, как он объявлен; None — не проверять."""
    k = Decimal(outlier_k) if outlier_k is not None else None
    by_series: dict[tuple, list[Row]] = {}
    for r in rows:
        by_series.setdefault(r.series, []).append(r)

    series_out, gaps, irregular, duplicates, unit_changes = [], [], [], [], []
    outliers, not_applicable = [], []
    region_periods: dict[tuple[str, str], dict[str, set]] = {}

    for series in sorted(by_series):
        ordered = sorted(by_series[series], key=lambda r: (r.period_start, r.period_end, r.line))
        by_period: dict[tuple[str, str], list[Row]] = {}
        for r in ordered:
            by_period.setdefault(r.period, []).append(r)
        periods = list(by_period)
        base = series_dict(series)
        product, region, variable = series
        region_periods.setdefault((product, variable), {})[region] = set(periods)
        units = sorted({r.unit for r in ordered})
        series_out.append({**base, "rows": len(ordered), "distinct_periods": len(periods),
                           "first_period": _period(periods[0]), "last_period": _period(periods[-1]), "units": units})

        for period, group in by_period.items():
            if len(group) > 1:
                same = len({(r.decimal, r.unit) for r in group}) == 1
                duplicates.append({**base, "period": _period(period),
                                   "kind": "identical" if same else "conflicting", "rows": [_row(r) for r in group]})

        lengths = {(to_date(e) - to_date(s)).days + 1 for s, e in periods}
        uniform_length = lengths.pop() if len(lengths) == 1 else None
        adjacent: dict[tuple, bool] = {}
        for prev, cur in pairwise(periods):
            gap, odd = _step_findings(prev, cur, step_days, uniform_length)
            adjacent[(prev, cur)] = gap is None and odd is None
            if gap:
                gaps.append({**base, **gap})
            if odd:
                irregular.append({**base, **odd})

        if len(units) > 1:
            changes = [{"period": _period(cur.period), "line": cur.line, "from": prev.unit, "to": cur.unit}
                       for prev, cur in pairwise(ordered) if prev.unit != cur.unit]
            unit_changes.append({**base, "units": units, "changes": changes})

        if k is not None:
            for prev, cur in pairwise(periods):
                a, b = by_period[prev], by_period[cur]
                pair = {**base, "previous_period": _period(prev), "period": _period(cur)}
                if len(a) != 1 or len(b) != 1:
                    not_applicable.append({**pair, "reason": "duplicate_period"})
                elif a[0].unit != b[0].unit:
                    not_applicable.append({**pair, "reason": "unit_change"})
                elif a[0].decimal <= 0 or b[0].decimal <= 0:
                    not_applicable.append({**pair, "reason": "non_positive_value"})
                else:
                    x, y = a[0].decimal, b[0].decimal
                    direction = "rise" if y > x * k else "fall" if y * k < x else None
                    if direction:
                        outliers.append({**pair, "direction": direction, "previous_value": a[0].value,
                                         "value": b[0].value, "previous_line": a[0].line, "line": b[0].line,
                                         "across_gap_or_irregular_step": not adjacent[(prev, cur)]})

    absent = []
    for (product, variable), regions in sorted(region_periods.items()):
        if len(regions) < 2:
            continue
        union = set().union(*regions.values())
        for region in sorted(regions):
            lacking = sorted(union - regions[region])
            if lacking:
                absent.append({"product": product, "region": region, "variable": variable,
                               "regions_compared": len(regions), "absent_periods": [_period(p) for p in lacking]})

    gap_rule = ({"name": "step_days", "step_days": step_days, "definition": GAP_RULES["step_days"]}
                if step_days is not None else {"name": "contiguous", "definition": GAP_RULES["contiguous"]})
    return {
        "rules": {
            "gap": gap_rule,
            "outlier": {"name": "step_ratio", "k": outlier_k, "definition": OUTLIER_RULE} if k is not None else None,
        },
        "counts": {
            "rows": len(rows), "series": len(series_out), "gaps": len(gaps), "irregular": len(irregular),
            "series_with_absent_periods": len(absent), "duplicates": len(duplicates),
            "unit_changes": len(unit_changes), "outliers": len(outliers) if k is not None else None,
        },
        "series": series_out,
        "gaps": gaps,
        "irregular": irregular,
        "absent_elsewhere": absent,
        "duplicates": duplicates,
        "unit_changes": unit_changes,
        "outliers": ({"status": "checked", "findings": outliers, "not_applicable": not_applicable} if k is not None
                     else {"status": "not_checked", "reason": "правило выбросов не объявлено параметром --outlier-rule",
                           "findings": [], "not_applicable": []}),
    }


def parse_outlier_rule(text: str | None) -> str | None:
    if text is None:
        return None
    m = OUTLIER_RE.match(text)
    if not m or Decimal(m.group(1)) <= 1:
        raise DataError("D_USAGE", "--outlier-rule: ожидается step_ratio:K, где K — десятичное число больше 1")
    return m.group(1)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_data.quality", allow_abbrev=False,
                                 description="Отчёт о качестве плоского файла. Ничего не исправляет.")
    ap.add_argument("tidy", help="плоский файл (mc_data/TIDY.md)")
    ap.add_argument("--step-days", type=int, help="объявленный шаг между началами соседних периодов, дней")
    ap.add_argument("--outlier-rule", help="объявленное правило выбросов: step_ratio:K")
    ap.add_argument("-o", "--out", help="файл отчёта JSON (по умолчанию стандартный вывод)")
    a = ap.parse_args(argv)

    if a.step_days is not None and a.step_days < 1:
        raise DataError("D_USAGE", "--step-days: нужно целое число не меньше 1")
    k = parse_outlier_rule(a.outlier_rule)
    path = Path(a.tidy)
    rows = read_tidy(path)
    report = {
        "tool": "mc_data.quality",
        "input": {"file": path.name, "sha256": sha256_bytes(read_bytes(path, "D_TIDY")), "rows": len(rows)},
        "input_modified": False,
        **analyse(rows, step_days=a.step_days, outlier_k=k),
    }
    emit(dump_json(report), a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
