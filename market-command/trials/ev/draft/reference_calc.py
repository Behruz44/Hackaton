"""Independent reference calculation for Evidence Verification (EV).

Not EV code and not MARKET COMMAND code. Written from the text of EV contract v0.1 with the corrections of
01_EV_ARCHITECTURE_REVIEW.md (section "Accepted interpretation"). It is a second implementation, not the truth: the
reference values in tests.json were written by hand BEFORE this file was run, and the file checks their arithmetic.

Run (standard library only):
    python -I -X utf8 reference_calc.py <case.json> <tests.json> <siat_1329.csv> <out.json>
"""
# ruff: noqa: INP001 - a standalone script run by path, not part of a package
from __future__ import annotations

import csv
import json
import re
import sys
from decimal import Decimal, getcontext
from pathlib import Path
from typing import Any

getcontext().prec = 28
D = Decimal
Json = dict[str, Any]
SUM_TOL = D("0.005")          # contract: tolerance of the line sum 0.5% (the contract threshold is not changed)
SHARE_TOL = D("0.0005")       # share from the lines against the declared share: rounding to 3 digits
COMPUTED_TOL = D("0.000001")
MIN_CHECKS_FOR_PARTIAL = 2
NATIONAL = "Республика Узбекистан"
BANNED = re.compile(r"нарушени|сговор|картел|виновн|qoidabuzar|til biriktir|kartel|aybdor", re.IGNORECASE)
CONTEXT_PRODUCTS = ("Хлеб пшеничный из муки 1-го сорта", "Мука пшеничная первого сорта", "Пшеница")
ARGS = 4

R_PERIOD = "период документа не совпадает с периодом утверждения"


def cmp(op: str, computed: Decimal, value: Decimal, tol: Decimal) -> bool:
    """Compare the computed value with the claimed one under the claim operator."""
    if op == ">=":
        return computed >= value - tol
    if op == "<=":
        return computed <= value + tol
    if op == "=":
        return abs(computed - value) <= tol
    raise ValueError(op)


# ---------- document integrity ----------

def _sum_defects(integ: Json) -> list[str]:
    bad = []
    for tot_key, lines_key in (("declared_total", "lines"), ("declared_total_end", "lines_end")):
        tot, lines = integ.get(tot_key), integ.get(lines_key)
        if tot is None and lines is None:
            continue
        if tot is None or lines is None:
            bad.append(f"incomplete:{lines_key}")
            continue
        s = sum(D(str(x)) for x in lines)
        if abs(s - D(str(tot))) > SUM_TOL * abs(D(str(tot))):
            bad.append(f"sum_mismatch:{lines_key}")
    return bad


def _share_defects(doc: Json, integ: Json) -> list[str]:
    if doc.get("kind") != "cost_breakdown" or not integ.get("lines") or not integ.get("declared_total"):
        return []
    base = {ln["item"]: D(str(ln["value"])) for ln in doc.get("lines_base", [])}
    tot = D(str(integ["declared_total"]))
    return [f"share_mismatch:{k}" for k, f in doc.get("fields", {}).items()
            if k.startswith("cost_share.") and k[11:] in base
            and abs(base[k[11:]] / tot - D(str(f["value"]))) > SHARE_TOL]


def _field_defects(doc: Json) -> list[str]:
    bad = []
    shares = [D(str(f["value"])) for k, f in doc.get("fields", {}).items() if k.startswith("cost_share.")]
    if shares and sum(shares) > D(1) + SHARE_TOL:
        bad.append("shares_exceed_one")
    for k, f in doc.get("fields", {}).items():
        want = "share" if k.startswith("cost_share.") else "ratio" if k.startswith("cost_change.") else None
        if want and f.get("unit") != want:
            bad.append(f"unit:{k}")
    return bad


def _series_defects(doc: Json) -> list[str]:
    bad = []
    seen = set()
    for row in doc.get("series", []):
        key = (row["month"], row.get("supplier"))
        if key in seen:
            bad.append(f"duplicate:{row['month']}")
        seen.add(key)
        if row.get("qty_t", 0) < 0 or row.get("price_per_kg", 1) <= 0:
            bad.append(f"bad_value:{row['month']}")
    return bad


def integrity(doc: Json, claim: Json) -> list[str]:
    """List of defects; an empty list means the document is usable."""
    bad = []
    if doc.get("company_id") != claim["company_id"]:
        bad.append("wrong_company")
    period_to = claim["metric"]["period"]["to"]
    # a document dated in the last month of the period or earlier cannot hold data for that whole month
    if doc.get("date", "")[:7] <= period_to:
        bad.append("dated_before_period_end")
    integ = doc.get("integrity")
    if integ is not None:
        bad += _sum_defects(integ)
        bad += _share_defects(doc, integ)
    return bad + _field_defects(doc) + _series_defects(doc)


# ---------- rules ----------

def series_value(doc: Json, month: str, how: str) -> Decimal | None:
    """Value of the document series in one month under the given aggregation."""
    rows = [r for r in doc.get("series", []) if r["month"] == month]
    if not rows:
        return None
    if how == "sum_qty":
        return sum((D(str(r["qty_t"])) for r in rows), D(0))
    if how == "qty_weighted_price":
        q = sum((D(str(r["qty_t"])) for r in rows), D(0))
        return sum((D(str(r["qty_t"])) * D(str(r["price_per_kg"])) for r in rows), D(0)) / q
    if how == "simple_mean_price":           # WRONG method, only for the trap in the tests
        return sum((D(str(r["price_per_kg"])) for r in rows), D(0)) / len(rows)
    raise ValueError(how)


def _decide(out: Json, m: Json, c: Decimal) -> Json:
    out["computed"] = c
    out["passed"] = cmp(m["operator"], c, D(str(m["value"])), D(str(m["tolerance"])))
    return out


def _check_market(out: Json, m: Json, market: dict[tuple[str, str], Decimal]) -> Json:
    c = market_change(market, m["product"], m["period"])
    if m.get("region", NATIONAL) != NATIONAL:
        out["reason"] = "в открытых данных только средние по стране; региональный показатель не раскрыт"
        out["context"] = c
        return out
    if c is None:
        return out
    return _decide(out, m, c)


def _check_pass_through(out: Json, claim: Json, req: Json, doc: Json) -> Json:
    m = claim["metric"]
    if doc.get("period") != m["period"]:
        out["reason"] = R_PERIOD
    elif doc.get("share_basis") != "unit_cost_at_period_start":
        out["reason"] = "доли не в себестоимости на начало периода — граница не определена"
    elif claim.get("scope") != "full":
        out["reason"] = "утверждение о частичном объяснении правилом не проверяется"
    else:
        f = doc["fields"]
        items = sorted({k.split(".", 1)[1] for k in req["inputs"]})
        c = sum((D(str(f[f"cost_share.{i}"]["value"])) * D(str(f[f"cost_change.{i}"]["value"])) for i in items), D(0))
        return _decide(out, m, c)
    return out


def _check_series(out: Json, m: Json, req: Json, doc: Json) -> Json:
    a = series_value(doc, m["period"]["from"], req["aggregation"])
    b = series_value(doc, m["period"]["to"], req["aggregation"])
    if a is None or b is None:
        out["reason"] = "в ряду нет значения на начало или конец периода утверждения"
        return out
    return _decide(out, m, b / a - 1)


def _check_value(out: Json, m: Json, req: Json, doc: Json) -> Json:
    fld = doc.get("fields", {}).get(req["inputs"][0])
    if fld is None:
        out["reason"] = "поля нет в документе"
    elif doc.get("period") != m["period"]:
        out["reason"] = R_PERIOD
    else:
        return _decide(out, m, D(str(fld["value"])))
    return out


def check(claim: Json, req: Json, docs: dict[str, Json], market: dict[tuple[str, str], Decimal]) -> Json:
    """One check of one required evidence entry."""
    m = claim["metric"]
    rule = req["rule"]
    out: Json = {"rule": rule, "passed": None, "computed": None, "doc_id": req.get("doc_id"), "reason": ""}
    if rule == "market_context":
        return _check_market(out, m, market)
    doc = docs.get(req.get("doc_id", ""))
    if doc is None:
        out["reason"] = "документа нет"
        return out
    defects = integrity(doc, claim)
    if defects:
        out["defective"] = defects
        out["reason"] = "документ не прошёл проверку целостности"
        return out
    if rule == "pass_through_bound":
        return _check_pass_through(out, claim, req, doc)
    if rule == "series_change":
        return _check_series(out, m, req, doc)
    if rule == "value_match":
        return _check_value(out, m, req, doc)
    raise ValueError(rule)


def status(checks: list[Json]) -> str:
    """Claim status from its checks."""
    if any(c["passed"] is False for c in checks):
        return "contradicted"
    if checks and all(c["passed"] is True for c in checks):
        return "supported"
    if len(checks) >= MIN_CHECKS_FOR_PARTIAL and any(c["passed"] is True for c in checks):
        return "partially_supported"
    return "insufficient_data"


# ---------- real data ----------

def load_market(path: str) -> dict[tuple[str, str], Decimal]:
    """National store prices from the tidy SIAT file: {(product, month): price}."""
    out: dict[tuple[str, str], Decimal] = {}
    with Path(path).open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["value"] and r["region"] == NATIONAL and r["variable"] == "retail_price_stores":
                out[r["product"], r["period_start"][:7]] = D(r["value"])
    return out


def market_change(market: dict[tuple[str, str], Decimal], product: str, period: Json) -> Decimal | None:
    """Relative change of the national price over the period, or None without both ends."""
    a, b = market.get((product, period["from"])), market.get((product, period["to"]))
    return None if a is None or b is None else b / a - 1


# ---------- run ----------

def run_case(case: Json, market: dict[tuple[str, str], Decimal]) -> Json:
    """Statuses and checks of every claim of the case."""
    docs = {d["doc_id"]: d for d in case["documents"]}
    res = {}
    for cl in case["claims"]:
        checks = [check(cl, r, docs, market) for r in cl["required_evidence"]]
        res[cl["claim_id"]] = {"status": status(checks), "checks": checks}
    return res


def apply_patch(case: Json, patch: Json) -> Json:
    """Copy of the case with the test patch applied."""
    c: Json = json.loads(json.dumps(case))
    docs = {d["doc_id"]: d for d in c["documents"]}
    for p in patch.get("doc_set", []):
        tgt = docs[p["doc_id"]]
        *path, last = p["path"]
        for k in path:
            tgt = tgt[k]
        tgt[last] = p["value"]
    for did in patch.get("doc_remove", []):
        c["documents"] = [d for d in c["documents"] if d["doc_id"] != did]
    c["documents"] += patch.get("doc_add", [])
    if "claim" in patch:
        c["claims"] = [patch["claim"]]
    return c


def fmt(x: Decimal | None) -> float | None:
    """Rounded float for the JSON report."""
    return None if x is None else float(round(x, 6))


def _test_row(case: Json, market: dict[tuple[str, str], Decimal], t: Json) -> Json:
    r = run_case(apply_patch(case, t.get("patch", {})), market)[t["claim_id"]]
    got = r["status"]
    comp = r["checks"][0]["computed"] if r["checks"] else None
    exp = t["expected"]
    ok = got == exp["status"]
    if "computed" in exp:
        ok = ok and comp is not None and abs(comp - D(str(exp["computed"]))) <= COMPUTED_TOL
    if "defect" in exp:
        ok = ok and any(d.startswith(exp["defect"]) for ch in r["checks"] for d in ch.get("defective", []))
    return {"id": t["id"], "expected": exp, "got_status": got, "got_computed": fmt(comp), "agree": ok}


def main(case_path: str, tests_path: str, csv_path: str, out_path: str) -> None:
    """Run the demonstration case and every test, write the report."""
    case = json.loads(Path(case_path).read_text(encoding="utf-8"))
    tests = json.loads(Path(tests_path).read_text(encoding="utf-8"))
    market = load_market(csv_path)
    demo = run_case(case, market)
    report: Json = {"demo": {k: {"status": v["status"],
                                 "checks": [{**c, "computed": fmt(c["computed"]),
                                             **({"context": fmt(c["context"])} if "context" in c else {})}
                                            for c in v["checks"]]} for k, v in demo.items()},
                    "market_context": {p: fmt(market_change(market, p, {"from": "2025-10", "to": "2026-10"}))
                                       for p in CONTEXT_PRODUCTS},
                    "tests": [_test_row(case, market, t) for t in tests["tests"]]}
    n_ok = sum(t["agree"] for t in report["tests"])
    # trap: unweighted mean price of B-D2
    docs = {d["doc_id"]: d for d in case["documents"]}
    a = series_value(docs["B-D2"], "2025-10", "simple_mean_price")
    b = series_value(docs["B-D2"], "2026-10", "simple_mean_price")
    report["trap_unweighted_B_D2"] = None if a is None or b is None else fmt(b / a - 1)
    # price synchronicity (an observation, not a status)
    report["price_notices"] = {d["doc_id"]: fmt(D(str(d["price_after"])) / D(str(d["price_before"])) - 1)
                               for d in case["documents"] if d["kind"] == "price_notice"}
    text = json.dumps(report, ensure_ascii=False)
    report["banned_words_in_output"] = sorted(set(BANNED.findall(text)))
    report["summary"] = f"{n_ok}/{len(tests['tests'])} эталонов совпали с независимым пересчётом"
    with Path(out_path).open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    out = sys.stdout
    out.write(report["summary"] + "\n")
    for t in report["tests"]:
        if not t["agree"]:
            out.write(f"РАСХОЖДЕНИЕ {t}\n")


if __name__ == "__main__":
    main(*sys.argv[1:1 + ARGS])
