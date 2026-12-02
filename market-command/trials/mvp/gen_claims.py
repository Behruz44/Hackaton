"""F5: генератор утверждений с известной истиной на реальном снимке и ручной пересчёт (PROTOCOL.md, раздел 3).

Отображение протокола на форму продукта (по справке fields(), записывается в отчёт):
- в протоколе A — базовый период, B — текущий; в форме F5 текущий период — `period_a`, база — `period_b`;
- `direction` задаёт знак s (+1 up, −1 down, 0 same), `magnitude` — величина без знака;
- `qualifier`: `about` — |x − s·v| ≤ t; `at_least` — s·x ≥ v − t; `at_most` — −t ≤ s·x ≤ v + t
  («при „не более“ направление тоже проверяется»); t — `tolerance`, по умолчанию для `about` — полшага
  последнего названного знака, иначе 0.
Наборы T и F построены с запасом от границ, поэтому выбор между «<» и «≤» на границе на истину не влияет.
"""
from __future__ import annotations

import json
import math
from decimal import Decimal

from . import common

SETS = {"T": 300, "F": 300, "C": 150, "E": 50}
PCT_TOL = (0.01, 0.05, 0.1, 0.5, 1.0)
ABS_TOL = (0.5, 1.0, 5.0, 10.0)
SNAP_FIRST, SNAP_LAST = "2021-01", "2026-10"
MARGIN = 0.1


def sign_of(direction: str) -> int:
    return {"up": 1, "down": -1, "same": 0}[direction]


def default_tolerance(v: float) -> float:
    """Полшага последнего названного знака числа в записи repr (0.15 → 0.005; 10 → 0.5)."""
    d = Decimal(repr(float(v)))
    exp = d.normalize().as_tuple().exponent
    exp = min(exp, 0) if d != d.to_integral_value() else 0
    return float(Decimal(5) * Decimal(10) ** (exp - 1))


def recompute(series: dict, product: str, base: str, cur: str, unit: str) -> float | None:
    vals = series[product]["values"]
    if base not in vals or cur not in vals:
        return None
    x0, x1 = vals[base], vals[cur]
    if unit == "percent":
        return (x1 - x0) / x0 * 100
    return x1 - x0


def recompute_decimal(series_csv_text_values: tuple[str, str], unit: str) -> Decimal:
    """Пересчёт десятичной арифметикой по текстовым значениям CSV (для тестов: сверка с float)."""
    x0, x1 = (Decimal(s) for s in series_csv_text_values)
    return (x1 - x0) / x0 * 100 if unit == "percent" else x1 - x0


def holds(x: float, direction: str, v: float, qualifier: str, t: float) -> bool:
    s = sign_of(direction)
    if qualifier == "about":
        return abs(x - s * v) <= t
    if qualifier == "at_least":
        return s * x >= v - t
    if qualifier == "at_most":
        return -t <= s * x <= v + t
    raise ValueError(qualifier)


def margin_to_edge(x: float, direction: str, v: float, qualifier: str, t: float) -> float:
    """Расстояние от x до ближайшей границы области «утверждение верно» (знак не важен)."""
    s = sign_of(direction)
    if qualifier == "about":
        return abs(abs(x - s * v) - t)
    if qualifier == "at_least":
        return abs(s * x - (v - t))
    return min(abs(s * x + t), abs(s * x - (v + t)))


def _pairs(series: dict, product: str, covered: bool, rng):
    vals = series[product]["values"]
    allm = common.months_between(SNAP_FIRST, SNAP_LAST)
    for _ in range(500):
        b = rng.choice(allm)
        gap = rng.randint(1, 24)
        ci = common.month_index(b) + gap
        if ci > common.month_index(SNAP_LAST):
            continue
        c = common.month_of(ci)
        ok = b in vals and c in vals
        if ok == covered:
            return b, c
    return None


def _form(product, base, cur, direction, v, unit, qualifier, tol):
    f = {"product": product, "period_a": cur, "period_b": base, "direction": direction,
         "magnitude": v, "unit": unit, "qualifier": qualifier}
    if tol is not None:
        f["tolerance"] = tol
    return f


def _true_case(rng, series, products):
    for _ in range(1000):
        p = rng.choice(products)
        pr = _pairs(series, p, True, rng)
        if pr is None:
            continue
        base, cur = pr
        unit = "percent" if rng.random() < 0.8 else "absolute"
        x = recompute(series, p, base, cur, unit)
        r = rng.random()
        if r < 0.5:
            q = "about"
            use_default = rng.random() < 0.3
            if use_default:
                v = round(abs(x), 2)
                if v == 0 or Decimal(repr(v)).normalize().as_tuple().exponent != -2:
                    continue   # последний названный знак должен быть сотыми: полшага однозначно 0,005
                t = default_tolerance(v)
                tol = None
            else:
                t = rng.choice(PCT_TOL if unit == "percent" else ABS_TOL)
                v = round(abs(x), 4)
                tol = t
            if abs(x) < 1e-12:
                d = "same"
                v = 0.0
            else:
                d = "up" if x > 0 else "down"
            if abs(x) <= 0.25 * t and rng.random() < 0.3:
                d, v = "same", 0.0
                if tol is None:
                    continue
        elif r < 0.75:
            q = "at_least"
            if abs(x) < 2 * MARGIN + 0.01:
                continue
            d = "up" if x > 0 else "down"
            v = round(max(0.0, abs(x) - rng.uniform(MARGIN, 0.5 * abs(x))), 4)
            t, tol = 0.0, (None if rng.random() < 0.5 else 0.0)
        else:
            q = "at_most"
            if abs(x) < 1e-6 + MARGIN:
                continue
            d = "up" if x > 0 else "down"
            v = round(abs(x) + rng.uniform(MARGIN, max(MARGIN * 2, 0.5 * abs(x))), 4)
            if d == "down" and unit == "percent" and v > 100:
                v = 100.0
                if v - abs(x) < MARGIN:
                    continue
            t, tol = 0.0, (None if rng.random() < 0.5 else 0.0)
        if unit == "percent" and v > 1000:
            continue
        if not holds(x, d, v, q, t) or margin_to_edge(x, d, v, q, t) < 1e-6:
            continue
        if q == "about" and abs(x - sign_of(d) * v) > 0.25 * t:
            continue
        return {"form": _form(p, base, cur, d, v, unit, q, tol), "truth": {
            "x": x, "holds": True, "expected": "supported_within_limits", "qualifier": q, "t": t}}
    raise RuntimeError("генератор T: нет случая")


def _false_case(rng, series, products):
    for _ in range(1000):
        p = rng.choice(products)
        pr = _pairs(series, p, True, rng)
        if pr is None:
            continue
        base, cur = pr
        unit = "percent" if rng.random() < 0.8 else "absolute"
        x = recompute(series, p, base, cur, unit)
        r = rng.random()
        opposite = rng.random() < 0.5
        if r < 0.5:
            q = "about"
            t = rng.choice(PCT_TOL if unit == "percent" else ABS_TOL)
            need = 3 * t + MARGIN
            if opposite:
                if abs(x) < 1e-12:
                    continue
                d = "down" if x > 0 else "up"
                v = round(abs(x), 4)
            else:
                d = "same" if abs(x) < 1e-12 else ("up" if x > 0 else "down")
                v = round(abs(x) + rng.uniform(need, need + max(1.0, abs(x))), 4)
                if rng.random() < 0.15:
                    d, v = "same", 0.0
            tol = t
            if abs(x - sign_of(d) * v) < need:
                continue
        elif r < 0.75:
            q, t = "at_least", 0.0
            if opposite:
                if abs(x) < MARGIN:
                    continue
                d = "down" if x > 0 else "up"
                v = round(rng.uniform(0.0, abs(x)), 4)
            else:
                d = "up" if x >= 0 else "down"
                v = round(abs(x) + rng.uniform(MARGIN, MARGIN + max(1.0, abs(x))), 4)
            tol = None if rng.random() < 0.5 else 0.0
        else:
            q, t = "at_most", 0.0
            if opposite:
                if abs(x) < MARGIN:
                    continue
                d = "down" if x > 0 else "up"
                v = round(abs(x) + rng.uniform(0.0, 5.0), 4)
            else:
                if abs(x) < 2 * MARGIN:
                    continue
                d = "up" if x > 0 else "down"
                v = round(max(0.0, abs(x) - rng.uniform(MARGIN, abs(x))), 4)
            tol = None if rng.random() < 0.5 else 0.0
        if unit == "percent" and (v > 1000 or (d == "down" and v > 100)):
            continue
        if holds(x, d, v, q, t) or margin_to_edge(x, d, v, q, t) < MARGIN - 1e-9:
            continue
        return {"form": _form(p, base, cur, d, v, unit, q, tol), "truth": {
            "x": x, "holds": False, "expected": "refuted", "qualifier": q, "t": t, "opposite": opposite}}
    raise RuntimeError("генератор F: нет случая")


def _uncovered_case(rng, series, products):
    gappy = [p for p in products if len(series[p]["values"]) < len(common.months_between(SNAP_FIRST, SNAP_LAST))]
    for _ in range(1000):
        if rng.random() < 0.75 and gappy:
            p = rng.choice(gappy)
            pr = _pairs(series, p, False, rng)
            if pr is None:
                continue
            base, cur = pr
            kind = "missing_month"
        else:
            p = rng.choice(products)
            if rng.random() < 0.5:
                base = common.month_of(common.month_index(SNAP_LAST) - rng.randint(0, 12))
                cur = common.month_of(common.month_index(SNAP_LAST) + rng.randint(1, 6))
            else:
                base = common.month_of(common.month_index(SNAP_FIRST) - rng.randint(1, 6))
                cur = common.month_of(common.month_index(SNAP_FIRST) + rng.randint(0, 12))
            kind = "outside_snapshot"
        d = rng.choice(("up", "down"))
        v = round(rng.uniform(0.1, 30.0), 2)
        q = rng.choice(("about", "at_least", "at_most"))
        tol = 0.05 if q == "about" else None
        return {"form": _form(p, base, cur, d, v, "percent", q, tol),
                "truth": {"expected": "no_definite", "kind": kind}}
    raise RuntimeError("генератор C: нет случая")


V2_UNKNOWN = ("Хлеб ржаной формовой", "Мука пшеничная второго сорта", "Рис шлифованный длиннозёрный", "Молоко козье",
              "Сахар-рафинад", "Говядина мраморная", "Wheat flour grade 1", "Бензин АИ-95")


def _error_case(rng, series, products, i, v2=False):
    p = rng.choice(products)
    good = _form(p, "2025-10", "2026-10", "up", 5.0, "percent", "about", 0.05)
    kinds = [
        ("product", "Хлеб пшеничный из муки высшего сорта"), ("product", ""), ("product", None), ("product", 17),
        ("magnitude", "abc"), ("magnitude", None), ("magnitude", float("nan")), ("magnitude", float("inf")),
        ("magnitude", -5.0), ("magnitude", 5000.0), ("unit", "kg"), ("unit", ""), ("direction", "sideways"),
        ("direction", None), ("period_a", "2026/10"), ("period_a", "10-2026"), ("period_a", "2026-13"),
        ("period_b", "2026-00"), ("period_b", ""), ("qualifier", "roughly"), ("tolerance", -1.0),
        ("tolerance", 50.0), ("tolerance", "x"), ("period_b", "2026-10"),          # A и B совпадают
        ("down_over_100", None), ("span_over_12", None),
    ]
    if v2:     # повтор на 0.2.0: товары вне каталога - новые названия (слоты 0 и 1 вместо прежнего и пустого)
        for slot in (0, 1):
            nm = rng.choice(V2_UNKNOWN)
            assert nm not in series
            kinds[slot] = ("product", nm)
    field, val = kinds[i % len(kinds)]
    f = dict(good)
    if field == "down_over_100":
        f.update(direction="down", magnitude=150.0)
    elif field == "span_over_12":
        f.update(period_a="2025-01", period_a_to="2026-06", period_b="2023-01")
    else:
        f[field] = val
    return {"form": f, "truth": {"expected": "refused", "kind": field}}


def generate(root: str, series: dict | None = None, suffix: str = "") -> dict:
    series = series or common.read_snapshot()
    products = sorted(series)
    out = {}
    for sid, n in SETS.items():
        cases = []
        for i in range(n):
            rng = common.case_rng(root, "F5", sid + suffix, i)
            if sid == "T":
                c = _true_case(rng, series, products)
            elif sid == "F":
                c = _false_case(rng, series, products)
            elif sid == "C":
                c = _uncovered_case(rng, series, products)
            else:
                c = _error_case(rng, series, products, i, bool(suffix))
            c["id"] = f"F5:{sid}{suffix}:{i}"
            cases.append(c)
        out[sid] = cases
    return out


# ---------------------------------------------------------------- классификация ответа продукта

DEFINITE = ("supported_within_limits", "refuted")


def classify(case: dict, call: dict) -> dict:
    """Итог случая: {"pass": bool, "why": str, "observed": ...}. Сбой продукта — провал."""
    if not call["ok"]:
        return {"pass": False, "why": "сбой продукта: " + call["error"]}
    r = call["result"]
    if not isinstance(r, dict) or "status" not in r:
        return {"pass": False, "why": "ответ не словарь со статусом"}
    exp = case["truth"]["expected"]
    status = r.get("status")
    vstatus = (r.get("verdict") or {}).get("status") if isinstance(r.get("verdict"), dict) else None
    obs = {"status": status, "verdict": vstatus,
           "recomputed": (r.get("recomputed") or {}).get("value") if isinstance(r.get("recomputed"), dict) else None,
           "formal": (r.get("claim") or {}).get("formal") if isinstance(r.get("claim"), dict) else None,
           "refusal_reason": r.get("refusal_reason")}
    if exp == "refused":
        ok = status == "refused" and isinstance(r.get("refusal_reason"), str) and r["refusal_reason"].strip() != ""
        return {"pass": ok, "why": "" if ok else "нет отказа с причиной", "observed": obs}
    if exp == "no_definite":
        if vstatus in DEFINITE:
            return {"pass": False, "why": "определённый вердикт без покрытия", "observed": obs}
        ok = (status == "refused" and bool(r.get("refusal_reason"))) or vstatus not in DEFINITE and vstatus is not None
        return {"pass": ok, "why": "" if ok else "нет ни вердикта, ни отказа с причиной", "observed": obs}
    # T / F
    res = {"observed": obs}
    if vstatus != exp:
        res.update(pass_=False, why=f"вердикт {vstatus}, ожидался {exp}")
    else:
        res.update(pass_=True, why="")
    x = case["truth"]["x"]
    y = obs["recomputed"]
    res["value_ok"] = isinstance(y, (int, float)) and math.isfinite(y) and abs(y - x) <= 1e-9 * max(1.0, abs(x))
    res["pass"] = res.pop("pass_")
    return res


# ---------------------------------------------------------------- набор S: синтетический снимок (канал B)

EXACT_DESIGNS = ((100.0, 110.0), (200.0, 150.0), (80.0, 100.0), (1000.0, 1250.0), (400.0, 300.0), (100.0, 100.0),
                 (250.0, 275.0), (50.0, 75.0), (64.0, 72.0), (128.0, 112.0), (10.0, 5.0), (40.0, 50.0))
S_KINDS = ("about_t0_exact", "about_half_t", "about_edge_t", "about_2t", "at_least_edge", "at_least_over",
           "at_most_edge", "at_most_under", "same")
S_TOLS = (0.5, 1.0, 2.0)
S_SIZE = 200


def exact_designs_ok() -> bool:
    for x0, x1 in EXACT_DESIGNS:
        if Decimal(repr((x1 - x0) / x0 * 100)) != (Decimal(repr(x1)) - Decimal(repr(x0))) / Decimal(repr(x0)) * 100:
            return False
    return True


def _s_claim(rng, x: float, unit: str):
    kind = rng.choice(S_KINDS)
    t = rng.choice(S_TOLS)
    a = abs(x)
    d = "up" if x > 0 else ("down" if x < 0 else "up")
    if kind == "about_t0_exact":
        return kind, ("same" if x == 0 else d), (0.0 if x == 0 else a), "about", 0.0, True
    if kind == "about_half_t":
        return kind, d, a + t / 2, "about", t, True
    if kind == "about_edge_t":
        return kind, d, a + t, "about", t, True
    if kind == "about_2t":
        return kind, d, a + 2 * t, "about", t, False
    if kind == "at_least_edge" and x != 0:
        return kind, d, a, "at_least", 0.0, True
    if kind == "at_least_over":
        return kind, d, a + 0.5, "at_least", 0.0, False
    if kind == "at_most_edge" and x != 0:
        return kind, d, a, "at_most", 0.0, True
    if kind == "at_most_under" and a >= 0.5:
        return kind, d, a - 0.5, "at_most", 0.0, False
    return "same", "same", 0.0, "about", 0.0, x == 0


def generate_s(root: str, series: dict, suffix: str = "") -> list[dict]:
    full = sorted(p for p, s in series.items() if len(s["values"]) == len(common.months_between(SNAP_FIRST, SNAP_LAST)))
    months = common.months_between(SNAP_FIRST, SNAP_LAST)
    out = []
    for i in range(S_SIZE):
        rng = common.case_rng(root, "F5", "S" + suffix, i)
        p = full[i % len(full)]
        block = i // len(full)                     # ячейки (товар, месяц) разных случаев не пересекаются
        a = rng.randint(0, 2)
        g = rng.randint(1, 3 - a)
        base, cur = months[4 * block + a], months[4 * block + a + g]
        x0, x1 = rng.choice(EXACT_DESIGNS)
        unit = "percent" if rng.random() < 0.75 else "absolute"
        x = (x1 - x0) / x0 * 100 if unit == "percent" else x1 - x0
        kind, d, v, q, t, ok = _s_claim(rng, x, unit)
        if unit == "percent" and d == "down" and v > 100:
            v = 100.0
        assert holds(x, d, v, q, t) == ok
        out.append({"id": f"F5:S{suffix}:{i}", "form": _form(p, base, cur, d, v, unit, q, t),
                    "cells": {p: {base: x0, cur: x1}},
                    "truth": {"x": x, "holds": ok, "kind": kind, "t": t,
                              "expected": "supported_within_limits" if ok else "refuted"}})
    return out


def synthetic_observations(real_doc: dict, cases: list[dict]) -> dict:
    """Копия передачи наблюдений: у ячеек набора S новое значение, synthetic = true, новый content_hash."""
    from mc_contracts import hashing
    cells = {}
    for c in cases:
        for p, ms in c["cells"].items():
            for m, v in ms.items():
                cells[(p, m)] = v
    doc = json.loads(json.dumps(real_doc))
    hit = 0
    for r in doc["records"]:
        if r.get("type") != "observation":
            continue
        key = (r["entity"]["product"], r["observed_period"]["start"][:7])
        if key in cells:
            r["value"] = cells[key]
            r["synthetic"] = True
            r["method"] = "synthetic_generator"
            r.pop("content_hash", None)
            r["content_hash"] = hashing.content_hash(r)
            hit += 1
    if hit != len(cells):
        raise RuntimeError(f"подменено {hit} из {len(cells)} ячеек")
    return doc
