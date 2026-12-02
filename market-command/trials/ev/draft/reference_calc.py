"""Independent reference calculation for Evidence Verification (EV).

Not EV code and not MARKET COMMAND code. Written from the text of EV contract v0.1 with the corrections of
01_EV_ARCHITECTURE_REVIEW.md (section "Accepted interpretation"). It is a second implementation, not the truth: the
reference values in tests.json were written by hand BEFORE this file was run, and the file checks their arithmetic.

Run (standard library only):
    python -I -X utf8 reference_calc.py <case.json> <tests.json> <siat_1329.csv> <out.json>
"""
from __future__ import annotations

import csv
import json
import re
import sys
from decimal import Decimal, getcontext

getcontext().prec = 28
D = Decimal
SUM_TOL = D("0.005")          # contract: tolerance of the line sum 0.5% (the contract threshold is not changed)
SHARE_TOL = D("0.0005")       # share from the lines against the declared share: rounding to 3 digits
NATIONAL = "Республика Узбекистан"
BANNED = re.compile(r"нарушени|сговор|картел|виновн|qoidabuzar|til biriktir|kartel|aybdor", re.I)


def cmp(op: str, computed: D, value: D, tol: D) -> bool:
    if op == ">=":
        return computed >= value - tol
    if op == "<=":
        return computed <= value + tol
    if op == "=":
        return abs(computed - value) <= tol
    raise ValueError(op)


# ---------- document integrity ----------

def integrity(doc: dict, claim: dict) -> list[str]:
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
        if doc.get("kind") == "cost_breakdown" and integ.get("lines") and integ.get("declared_total"):
            base = {ln["item"]: D(str(ln["value"])) for ln in doc.get("lines_base", [])}
            tot = D(str(integ["declared_total"]))
            for k, f in doc.get("fields", {}).items():
                if k.startswith("cost_share.") and k[11:] in base:
                    if abs(base[k[11:]] / tot - D(str(f["value"]))) > SHARE_TOL:
                        bad.append(f"share_mismatch:{k}")
    shares = [D(str(f["value"])) for k, f in doc.get("fields", {}).items() if k.startswith("cost_share.")]
    if shares and sum(shares) > D(1) + SHARE_TOL:
        bad.append("shares_exceed_one")
    for k, f in doc.get("fields", {}).items():
        want = "share" if k.startswith("cost_share.") else "ratio" if k.startswith("cost_change.") else None
        if want and f.get("unit") != want:
            bad.append(f"unit:{k}")
    seen = set()
    for row in doc.get("series", []):
        key = (row["month"], row.get("supplier"))
        if key in seen:
            bad.append(f"duplicate:{row['month']}")
        seen.add(key)
        if row.get("qty_t", 0) < 0 or row.get("price_per_kg", 1) <= 0:
            bad.append(f"bad_value:{row['month']}")
    return bad


# ---------- rules ----------

def series_value(doc: dict, month: str, how: str):
    rows = [r for r in doc.get("series", []) if r["month"] == month]
    if not rows:
        return None
    if how == "sum_qty":
        return sum(D(str(r["qty_t"])) for r in rows)
    if how == "qty_weighted_price":
        q = sum(D(str(r["qty_t"])) for r in rows)
        return sum(D(str(r["qty_t"])) * D(str(r["price_per_kg"])) for r in rows) / q
    if how == "simple_mean_price":           # WRONG method, only for the trap in the tests
        return sum(D(str(r["price_per_kg"])) for r in rows) / len(rows)
    raise ValueError(how)


def check(claim: dict, req: dict, docs: dict, market: dict) -> dict:
    m = claim["metric"]
    op, value, tol = m["operator"], D(str(m["value"])), D(str(m["tolerance"]))
    rule = req["rule"]
    out = {"rule": rule, "passed": None, "computed": None, "doc_id": req.get("doc_id"), "reason": ""}
    if rule == "market_context":
        if m.get("region", NATIONAL) != NATIONAL:
            out["reason"] = "в открытых данных только средние по стране; региональный показатель не раскрыт"
            out["context"] = market_change(market, m["product"], m["period"])
            return out
        c = market_change(market, m["product"], m["period"])
        out["computed"] = c
        out["passed"] = cmp(op, c, value, tol)
        return out
    doc = docs.get(req.get("doc_id"))
    if doc is None:
        out["reason"] = "документа нет"
        return out
    defects = integrity(doc, claim)
    if defects:
        out["defective"] = defects
        out["reason"] = "документ не прошёл проверку целостности"
        return out
    if doc.get("period") != m["period"] and rule == "pass_through_bound":
        out["reason"] = "период документа не совпадает с периодом утверждения"
        return out
    if rule == "pass_through_bound":
        if doc.get("share_basis") != "unit_cost_at_period_start":
            out["reason"] = "доли не в себестоимости на начало периода — граница не определена"
            return out
        if claim.get("scope") != "full":
            out["reason"] = "утверждение о частичном объяснении правилом не проверяется"
            return out
        f = doc["fields"]
        items = sorted({k.split(".", 1)[1] for k in req["inputs"]})
        c = sum(D(str(f[f"cost_share.{i}"]["value"])) * D(str(f[f"cost_change.{i}"]["value"])) for i in items)
        out["computed"] = c
        out["passed"] = cmp(op, c, value, tol)
        return out
    if rule == "series_change":
        a = series_value(doc, m["period"]["from"], req["aggregation"])
        b = series_value(doc, m["period"]["to"], req["aggregation"])
        if a is None or b is None:
            out["reason"] = "в ряду нет значения на начало или конец периода утверждения"
            return out
        c = b / a - 1
        out["computed"] = c
        out["passed"] = cmp(op, c, value, tol)
        return out
    if rule == "value_match":
        fld = doc.get("fields", {}).get(req["inputs"][0])
        if fld is None:
            out["reason"] = "поля нет в документе"
            return out
        if doc.get("period") != m["period"]:
            out["reason"] = "период документа не совпадает с периодом утверждения"
            return out
        c = D(str(fld["value"]))
        out["computed"] = c
        out["passed"] = cmp(op, c, value, tol)
        return out
    raise ValueError(rule)


def status(checks: list[dict]) -> str:
    if any(c["passed"] is False for c in checks):
        return "contradicted"
    if checks and all(c["passed"] is True for c in checks):
        return "supported"
    if len(checks) >= 2 and any(c["passed"] is True for c in checks):
        return "partially_supported"
    return "insufficient_data"


# ---------- real data ----------

def load_market(path: str) -> dict:
    out: dict = {}
    with open(path, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["value"] and r["region"] == NATIONAL and r["variable"] == "retail_price_stores":
                out[(r["product"], r["period_start"][:7])] = D(r["value"])
    return out


def market_change(market: dict, product: str, period: dict):
    a, b = market.get((product, period["from"])), market.get((product, period["to"]))
    return None if a is None or b is None else b / a - 1


# ---------- run ----------

def run_case(case: dict, market: dict) -> dict:
    docs = {d["doc_id"]: d for d in case["documents"]}
    res = {}
    for cl in case["claims"]:
        checks = [check(cl, r, docs, market) for r in cl["required_evidence"]]
        res[cl["claim_id"]] = {"status": status(checks), "checks": checks}
    return res


def apply_patch(case: dict, patch: dict) -> dict:
    c = json.loads(json.dumps(case))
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


def fmt(x):
    return None if x is None else float(round(x, 6))


def main(case_path, tests_path, csv_path, out_path):
    case = json.load(open(case_path, encoding="utf-8"))
    tests = json.load(open(tests_path, encoding="utf-8"))
    market = load_market(csv_path)
    demo = run_case(case, market)
    report = {"demo": {k: {"status": v["status"],
                           "checks": [{**c, "computed": fmt(c["computed"]),
                                       **({"context": fmt(c["context"])} if "context" in c else {})}
                                      for c in v["checks"]]} for k, v in demo.items()},
              "market_context": {p: fmt(market_change(market, p, {"from": "2025-10", "to": "2026-10"}))
                                 for p in ("Хлеб пшеничный из муки 1-го сорта", "Мука пшеничная первого сорта", "Пшеница")},
              "tests": []}
    n_ok = 0
    for t in tests["tests"]:
        c = apply_patch(case, t.get("patch", {}))
        r = run_case(c, market)[t["claim_id"]]
        got = r["status"]
        comp = r["checks"][0]["computed"] if r["checks"] else None
        ok = got == t["expected"]["status"]
        if "computed" in t["expected"]:
            ok = ok and comp is not None and abs(comp - D(str(t["expected"]["computed"]))) <= D("0.000001")
        if "defect" in t["expected"]:
            ok = ok and any(d.startswith(t["expected"]["defect"]) for ch in r["checks"] for d in ch.get("defective", []))
        n_ok += ok
        report["tests"].append({"id": t["id"], "expected": t["expected"], "got_status": got, "got_computed": fmt(comp),
                                "agree": ok})
    # trap: unweighted mean price of B-D2
    docs = {d["doc_id"]: d for d in case["documents"]}
    a = series_value(docs["B-D2"], "2025-10", "simple_mean_price")
    b = series_value(docs["B-D2"], "2026-10", "simple_mean_price")
    report["trap_unweighted_B_D2"] = fmt(b / a - 1)
    # price synchronicity (an observation, not a status)
    report["price_notices"] = {d["doc_id"]: fmt(D(str(d["price_after"])) / D(str(d["price_before"])) - 1)
                               for d in case["documents"] if d["kind"] == "price_notice"}
    text = json.dumps(report, ensure_ascii=False)
    report["banned_words_in_output"] = sorted(set(BANNED.findall(text)))
    report["summary"] = f"{n_ok}/{len(tests['tests'])} эталонов совпали с независимым пересчётом"
    json.dump(report, open(out_path, "w", encoding="utf-8", newline="\n"), ensure_ascii=False, indent=1)
    print(report["summary"])
    for t in report["tests"]:
        if not t["agree"]:
            print("РАСХОЖДЕНИЕ", t)


if __name__ == "__main__":
    main(*sys.argv[1:5])
