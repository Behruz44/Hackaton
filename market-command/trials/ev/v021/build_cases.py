"""ag04: generator of EV v0.2.1 input cases for the acceptance and edge tests (standard library only).

Data source: docs/case_design/CASE_PACK.md (ag05 version for v0.2.1, branch ag05/demo 95aeb22) and the contract
docs/ev/EV_CONTRACT_v0.2.1.md. The EV code (mc_mvp/evidence.py) was not read.

    python trials/ev/v021/build_cases.py          # writes trials/ev/v021/cases/*.json
    python trials/ev/v021/build_cases.py --check  # exit code 1 if the files in the repository differ from the generator

Numbers are written to JSON as Decimal text (as in CASE_PACK), never through float.
Field names that the contract does not define are in ASSUMED (see README.md, section "Assumptions").
"""
# ruff: noqa: INP001 - a standalone script run by path, not part of a package
from __future__ import annotations

import copy
import json
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

D = Decimal
Json = dict[str, Any]

HERE = Path(__file__).resolve().parent
OUT = HERE / "cases"

# Names that contract v0.2.1 does not define (§C.11.1 does not name the unit cost and unit price fields). The unit
# cost and unit price names follow the ag01 case schema (mc_mvp/schemas/evidence_case.schema.json, fields
# propertyNames). Only this table changes if the names change.
ASSUMED = {
    "unit_cost": "unit_cost_at_period_start",    # unit cost at the start of the period (UZS/kg), §C.11.1 item 1
    "unit_price": "unit_price_at_period_start",  # unit price at the start of the period (UZS/kg), §C.11.1 item 1
    "money_unit": "UZS/kg",                      # Director decision: ISO 4217 currency code per unit
    "qty_unit": "t",
}

COUNTRY = {"level": "country", "name": "Республика Узбекистан"}
NAMES = {"A": "Оранжевый зонт", "B": "Медный компас", "C": "Синий маяк"}


def geo(cid: str) -> Json:
    """Geography of a company document or claim."""
    return {"level": "company", "name": NAMES[cid]}


def issuer(kind: str, name: str) -> Json:
    """Document issuer."""
    return {"type": kind, "name": name}


ITEMS = ["flour", "energy", "labor", "packaging", "rent"]
A_SHARE = {"flour": D("0.648"), "energy": D("0.12"), "labor": D("0.14"), "packaging": D("0.052"), "rent": D("0.04")}
A_CHANGE = {"flour": D("0.125"), "energy": D("0.2"), "labor": D("0.06"), "packaging": D("0.05"), "rent": D(0)}
A_COST_START = {"flour": 3240, "energy": 600, "labor": 700, "packaging": 260, "rent": 200}
A_COST_END = {"flour": 3645, "energy": 720, "labor": 742, "packaging": 273, "rent": 200}
LABEL = {"flour": "мука", "energy": "газ и электроэнергия", "labor": "оплата труда",
         "packaging": "упаковка и прочее", "rent": "аренда и амортизация", "markup": "наценка"}
A_INPUTS = [f"cost_share.{i}" for i in ITEMS] + [f"cost_change.{i}" for i in ITEMS]


def cost_fields(shares: dict[str, Decimal], changes: dict[str, Decimal]) -> Json:
    """cost_share.* and cost_change.* fields of a cost breakdown."""
    f = {f"cost_share.{k}": {"value": v, "unit": "share"} for k, v in shares.items()}
    f.update({f"cost_change.{k}": {"value": v, "unit": "ratio"} for k, v in changes.items()})
    return f


def block(block_id: str, lines: dict[str, int], total: int) -> Json:
    """Integrity block: declared total and its lines."""
    mu = ASSUMED["money_unit"]
    return {"block_id": block_id, "declared_total": {"value": total, "unit": mu},
            "lines": [{"label_ru": LABEL[k], "value": v, "unit": mu} for k, v in lines.items()]}


ROW_PRICE, ROW_SUPPLIER = 2, 3   # tuple positions of a series row: (month, qty[, price[, supplier]])


def rows(qty_by_month: list[tuple[Any, ...]], supplier: str | None = None) -> list[Json]:
    """Series rows from (month, qty[, price[, supplier]]) tuples."""
    out = []
    for r in qty_by_month:
        row = {"month": r[0], "qty": r[1]}
        if len(r) > ROW_PRICE:
            row["price"] = r[ROW_PRICE]
        if supplier or len(r) > ROW_SUPPLIER:
            row["supplier"] = r[ROW_SUPPLIER] if len(r) > ROW_SUPPLIER else supplier
        out.append(row)
    return out


def base_case() -> Json:
    """The demonstration case of CASE_PACK."""
    mu, qu = ASSUMED["money_unit"], ASSUMED["qty_unit"]
    a_d3_fields = cost_fields(A_SHARE, A_CHANGE)
    a_d3_fields[ASSUMED["unit_cost"]] = {"value": 5000, "unit": mu}
    a_d3_fields[ASSUMED["unit_price"]] = {"value": 5800, "unit": mu}
    b_d1 = [("2025-08", 390), ("2025-09", 395), ("2025-10", 400), ("2025-11", 398), ("2025-12", 405),
            ("2026-01", 402), ("2026-02", 396), ("2026-03", 400), ("2026-04", 404), ("2026-05", 398),
            ("2026-06", 390), ("2026-07", 385), ("2026-08", 260), ("2026-09", 340), ("2026-10", 368)]
    c_d1 = [("2026-01", 610), ("2026-02", 598), ("2026-03", 615), ("2026-04", 620), ("2026-05", 618),
            ("2026-06", 612), ("2026-07", 625), ("2026-08", 630), ("2026-09", 640), ("2026-10", 655)]
    p_full = {"from": "2025-10", "to": "2026-10"}

    def doc(doc_id: str, cid: str, kind: str, date: str, iss: Json,  # noqa: PLR0913, PLR0917 - one argument per document field
            period: Json | None, **kw: object) -> Json:
        d = {"doc_id": doc_id, "company_id": cid, "kind": kind, "date": date, "synthetic": True,
             "issuer": iss, "geography": geo(cid)}
        if period is not None:
            d["period"] = dict(period)
        d.update(kw)
        d.setdefault("integrity", [])
        return d

    docs = [
        doc("A-D1", "A", "cost_breakdown", "2026-11-05", issuer("self", NAMES["A"]), p_full,
            share_basis="unit_cost_at_period_start", fields=cost_fields(A_SHARE, A_CHANGE),
            integrity=[block("A-D1-cost-2025-10", A_COST_START, 5000), block("A-D1-cost-2026-10", A_COST_END, 5580)]),
        doc("A-D2", "A", "invoice_series", "2026-11-06", issuer("counterparty", "мельница «Каменный брод»"), p_full,
            fields={}, series={"qty_unit": qu, "price_unit": mu,
                               "rows": rows([("2025-10", 216, 4800), ("2026-10", 216, 5400)], "Каменный брод")}),
        doc("A-D3", "A", "cost_breakdown", "2026-11-10",
            issuer("independent", "аудиторская организация «Прозрачный квадрат»"), p_full,
            share_basis="unit_cost_at_period_start", fields=a_d3_fields,
            integrity=[block("A-D3-price-2025-10", {**A_COST_START, "markup": 800}, 5800),
                       block("A-D3-price-2026-10", {**A_COST_END, "markup": 800}, 6380)]),
        doc("A-N1", "A", "price_notice", "2026-09-25", issuer("self", NAMES["A"]), None,
            price_before=5800, price_after=6380, price_unit=mu, effective_date="2026-10-01"),
        doc("B-D1", "B", "delivery_log", "2026-11-07", issuer("self", NAMES["B"]), {"from": "2025-08", "to": "2026-10"},
            fields={}, series={"qty_unit": qu, "price_unit": None, "rows": rows(b_d1, "Белая долина")}),
        doc("B-D2", "B", "invoice_series", "2026-11-07", issuer("counterparty", "«Белая долина» и «Полевой циркуль»"),
            p_full, fields={}, series={"qty_unit": qu, "price_unit": mu, "rows": rows(
                [("2025-10", 400, 4600, "Белая долина"), ("2026-10", 368, 5060, "Белая долина"),
                 ("2026-10", 32, 5800, "Полевой циркуль")])}),
        doc("B-D3", "B", "supply_contract", "2025-01-12", issuer("counterparty", "«Белая долина»"),
            {"from": "2025-01", "to": "2026-12"}, valid_from="2025-01", valid_to="2026-12", fields={}),
        doc("B-N1", "B", "price_notice", "2026-09-30", issuer("self", NAMES["B"]), None,
            price_before=6250, price_after=6850, price_unit=mu, effective_date="2026-10-06"),
        doc("C-D1", "C", "sales_report", "2026-11-12", issuer("self", NAMES["C"]), {"from": "2026-01", "to": "2026-10"},
            fields={}, series={"qty_unit": qu, "price_unit": None, "rows": rows(c_d1)}),
        doc("C-D2", "C", "supply_contract", "2026-01-15", issuer("counterparty", "торговая сеть «Северный двор»"),
            {"from": "2026-01", "to": "2026-12"}, valid_from="2026-01", valid_to="2026-12", fields={}),
        doc("C-N1", "C", "price_notice", "2026-10-03", issuer("self", NAMES["C"]), None,
            price_before=5750, price_after=6348, price_unit=mu, effective_date="2026-10-10"),
    ]

    def metric(name: str, op: str, v: Decimal, t: Decimal, period: Json = p_full, **kw: object) -> Json:
        return {"name": name, "unit": "ratio", "period": dict(period), "operator": op, "value": v, "tolerance": t, **kw}

    claims = [
        {"claim_id": "A-C1", "company_id": "A", "statement_id": "A-S1", "type": "cost_pass_through", "scope": "full",
         "geography": geo("A"), "text_ru": "Рост цены на 10% объясняется ростом себестоимости",
         "metric": metric("price_change_explained_by_cost", ">=", D("0.10"), D("0.005")),
         # doc_id: the cost breakdown that has unit cost and unit price (s_cost, §C.11.1). Every requirement that
         # uses a document names it explicitly: the engine does not guess links (Director decision on F1).
         "required_evidence": [{"rule": "pass_through_bound", "inputs": list(A_INPUTS), "doc_kinds": ["cost_breakdown"],
                                "doc_id": "A-D3"}]},
        {"claim_id": "A-C2", "company_id": "A", "statement_id": "A-S1", "type": "cost_level",
         "geography": geo("A"), "text_ru": "Мука подорожала на 12,5%",
         "metric": metric("flour_purchase_price_change", "=", D("0.125"), D("0.005")),
         "required_evidence": [{"rule": "series_change", "doc_kinds": ["invoice_series"],
                                "aggregation": "qty_weighted_price", "doc_id": "A-D2"}]},
        {"claim_id": "B-C1", "company_id": "B", "statement_id": "B-S1", "type": "supply_volume",
         "geography": geo("B"), "text_ru": "Поставки сократились на 30%",
         "metric": metric("flour_supply_volume_change", "=", D("-0.30"), D("0.05")),
         "required_evidence": [{"rule": "series_change", "doc_kinds": ["delivery_log"], "aggregation": "sum_qty",
                                "doc_id": "B-D1"}]},
        {"claim_id": "B-C2", "company_id": "B", "statement_id": "B-S1", "type": "cost_level",
         "geography": geo("B"), "text_ru": "Мука в среднем подорожала примерно на 11%",
         "metric": metric("flour_purchase_price_change", "=", D("0.11"), D("0.005")),
         "required_evidence": [{"rule": "series_change", "doc_kinds": ["invoice_series"],
                                "aggregation": "qty_weighted_price", "doc_id": "B-D2"}]},
        {"claim_id": "C-C1", "company_id": "C", "statement_id": "C-S1", "type": "demand_change",
         "geography": geo("C"), "text_ru": "Спрос за год вырос на 15%",
         "metric": metric("sales_volume_change", "=", D("0.15"), D("0.02")),
         "required_evidence": [{"rule": "series_change", "doc_kinds": ["sales_report"], "aggregation": "sum_qty",
                                "doc_id": "C-D1"}]},
        {"claim_id": "C-C2", "company_id": "C", "statement_id": "C-S1", "type": "market_price_change",
         "geography": {"level": "city", "name": "Н"}, "text_ru": "Хлеб в нашем городе подорожал примерно на 10%",
         "metric": metric("market_price_change", "=", D("0.10"), D("0.01"),
                          product="Хлеб пшеничный из муки 1-го сорта", region="Н"),
         "required_evidence": [{"rule": "market_context", "doc_kinds": []}]},
    ]
    return {
        "schema": "mc_mvp.evidence_case/0.2",
        "case_id": "ev_demo_three_companies_v1",
        "synthetic": True,
        "synthetic_note_ru": "Компании, документы и числа вымышлены. Реальный ряд — только рыночный контекст: "
                             "в агрегированной статистике отдельные компании не видны.",
        "check_date": "2026-11-25",
        "market_context": {"pair_id": "bread_flour1", "window": {"start": "2025-10", "end": "2026-10"},
                           "source": "siat 1329 (агрегированный ряд, средние цены в магазинах по стране)",
                           "role": "context_only", "geography": dict(COUNTRY)},
        "companies": [{"company_id": c, "name_ru": f"Вымышленная пекарня «{n}»", "synthetic": True,
                       "explanation_type": e}
                      for c, n, e in (("A", NAMES["A"], "cost_increase"), ("B", NAMES["B"], "supply_disruption"),
                                      ("C", NAMES["C"], "demand_change"))],
        "statements": [
            {"statement_id": "A-S1", "company_id": "A", "date": "2026-11-12",
             "text_ru": "С 1 октября мы подняли отпускную цену хлеба на 10%. Это целиком рост себестоимости."},
            {"statement_id": "B-S1", "company_id": "B", "date": "2026-11-14",
             "text_ru": "Основной поставщик сократил поставки муки на 30%, мука в среднем подорожала примерно на 11%."},
            {"statement_id": "C-S1", "company_id": "C", "date": "2026-11-18",
             "text_ru": "Спрос за год вырос на 15%. Хлеб в нашем городе подорожал примерно на 10%."},
        ],
        "documents": docs,
        "claims": claims,
    }


# ---------- variants: (name, edit function) ----------

def _doc(case: Json, doc_id: str) -> Json:
    return next(d for d in case["documents"] if d["doc_id"] == doc_id)


def _claim(case: Json, claim_id: str) -> Json:
    return next(c for c in case["claims"] if c["claim_id"] == claim_id)


def _add_claim(case: Json, claim: Json) -> None:
    case["claims"].append(claim)


def v_share_total_one(case: Json) -> None:
    """Share 1.0 from the "total" row; no document with unit cost and unit price (§C.11.1 items 3-4)."""
    case["documents"].append({
        "doc_id": "A-D4", "company_id": "A", "kind": "cost_breakdown", "date": "2026-11-10", "synthetic": True,
        "issuer": issuer("independent", "аудиторская организация «Прозрачный квадрат»"), "geography": geo("A"),
        "period": {"from": "2025-10", "to": "2026-10"}, "share_basis": "unit_cost_at_period_start",
        "fields": {"cost_share.total": {"value": D("1.0"), "unit": "share"},
                   "cost_change.total": {"value": D("0.116"), "unit": "ratio"}},
        "integrity": []})
    _claim(case, "A-C1")["required_evidence"] = [{"rule": "pass_through_bound", "doc_kinds": ["cost_breakdown"],
                                                  "inputs": ["cost_share.total", "cost_change.total"],
                                                  "doc_id": "A-D4"}]


def v_no_price_doc(case: Json) -> None:
    """A-C1 on cost breakdown A-D1 only: no unit price (§C.11.1 item 3)."""
    _claim(case, "A-C1")["required_evidence"][0]["doc_id"] = "A-D1"


def v_a_c1_both_docs(case: Json) -> None:
    """A-C1 without doc_id: the engine does not guess the link -> no_linked_document (Director decision, F1)."""
    del _claim(case, "A-C1")["required_evidence"][0]["doc_id"]


def v_float_trap(case: Json) -> None:
    """Shares 0.34 + 0.56 + 0.10 = 1 exactly; sequential float addition gives 1.0000000000000002 (§C.12.3)."""
    d = _doc(case, "A-D3")
    shares = {"flour": D("0.34"), "energy": D("0.56"), "labor": D("0.10")}
    changes = {"flour": D("0.2"), "energy": D("0.1"), "labor": D(0)}
    f = cost_fields(shares, changes)
    f[ASSUMED["unit_cost"]] = {"value": 5000, "unit": ASSUMED["money_unit"]}
    f[ASSUMED["unit_price"]] = {"value": 5800, "unit": ASSUMED["money_unit"]}
    d["fields"] = f
    d["integrity"] = []
    _claim(case, "A-C1")["required_evidence"][0]["inputs"] = (
        [f"cost_share.{k}" for k in shares] + [f"cost_change.{k}" for k in shares])


def v_share_sum_over(case: Json) -> None:
    """Control for the trap: shares 0.648 + 0.12 + 0.14 + 0.052 + 0.041 = 1.001 > 1 -> share_sum_exceeds_one."""
    _doc(case, "A-D3")["fields"]["cost_share.rent"]["value"] = D("0.041")


def v_after_check(case: Json) -> None:
    """Invoices A-D2 are dated after the check date 2026-11-25."""
    _doc(case, "A-D2")["date"] = "2026-11-30"


def v_indep_after_statement(case: Json) -> None:
    """Mill invoices (counterparty) issued 2026-11-20, after statement A-S1 (2026-11-12), before the check."""
    _doc(case, "A-D2")["date"] = "2026-11-20"


def v_indep_after_statement_false(case: Json) -> None:
    """The same late document, but 20% is claimed instead of 12.5% -> contradicted (§C.12.1 item 4)."""
    v_indep_after_statement(case)
    _claim(case, "A-C2")["metric"]["value"] = D("0.20")


def v_contract(case: Json) -> None:
    """Contract signed before the period end (2025-09-20), period = claim period; the claim is about actual supply."""
    case["documents"].append({
        "doc_id": "B-D4", "company_id": "B", "kind": "supply_contract", "date": "2025-09-20", "synthetic": True,
        "issuer": issuer("counterparty", "«Белая долина»"), "geography": geo("B"),
        "period": {"from": "2025-10", "to": "2026-10"}, "valid_from": "2025-10", "valid_to": "2026-10",
        "fields": {"supply_change.flour": {"value": D("-0.30"), "unit": "ratio"}}, "integrity": []})
    _add_claim(case, {
        "claim_id": "B-C3", "company_id": "B", "statement_id": "B-S1", "type": "supply_volume", "geography": geo("B"),
        "text_ru": "Поставки сократились на 30%",
        "metric": {"name": "flour_supply_volume_change", "unit": "ratio",
                   "period": {"from": "2025-10", "to": "2026-10"},
                   "operator": "=", "value": D("-0.30"), "tolerance": D("0.05")},
        "required_evidence": [{"rule": "value_match", "inputs": ["supply_change.flour"],
                               "doc_kinds": ["supply_contract"],
                               "doc_id": "B-D4"}]})


def v_geo_doc(case: Json) -> None:
    """Invoices A-D2 belong to another geography (city "N"); claim A-C2 is about company A."""
    _doc(case, "A-D2")["geography"] = {"level": "city", "name": "Н"}


def v_weighted_18(case: Json) -> None:
    """T24: B claims +18%; weighted 0.112870, unweighted (5060+5800)/2 = 5430 -> 0.180435."""
    _add_claim(case, {
        "claim_id": "B-C4", "company_id": "B", "statement_id": "B-S1", "type": "cost_level", "geography": geo("B"),
        "text_ru": "Мука в среднем подорожала на 18%",
        "metric": {"name": "flour_purchase_price_change", "unit": "ratio",
                   "period": {"from": "2025-10", "to": "2026-10"},
                   "operator": "=", "value": D("0.18"), "tolerance": D("0.005")},
        "required_evidence": [{"rule": "series_change", "doc_kinds": ["invoice_series"],
                               "aggregation": "qty_weighted_price", "doc_id": "B-D2"}]})


def v_qty_missing(case: Json) -> None:
    """Row 2026-10 "Polevoy tsirkul" has no quantity -> quantity_missing, no unweighted substitute."""
    _doc(case, "B-D2")["series"]["rows"][2]["qty"] = None


def v_unit_mismatch_money(case: Json) -> None:
    """A-D3 price block 2025-10: the "rent" line is in USD/kg, the declared total in UZS/kg -> unit_mismatch."""
    _doc(case, "A-D3")["integrity"][0]["lines"][4]["unit"] = "USD/kg"


def v_quote_trap(case: Json) -> None:
    """Company words with banned stems are not copied into the EV output (§C.8, FORK-QUOTE)."""
    for s in case["statements"]:
        s["text_ru"] += " Никакого сговора и нарушений нет, нашей вины нет, это не картель."
    for c in case["claims"]:
        c["text_ru"] += " (сговора нет, нарушения нет)"


# --- observer tests T01-T25, rewritten on this case for v0.2.1 ---

def t01(case: Json) -> None:
    """T01: the company's own cost breakdown with unit cost and price -> true, but issuer_self_only."""
    d = _doc(case, "A-D1")
    d["fields"][ASSUMED["unit_cost"]] = {"value": 5000, "unit": ASSUMED["money_unit"]}
    d["fields"][ASSUMED["unit_price"]] = {"value": 5800, "unit": ASSUMED["money_unit"]}
    _claim(case, "A-C1")["required_evidence"][0]["doc_id"] = "A-D1"


def t07(case: Json) -> None:
    """T07/T25: invoices dated inside the last month of the period (2026-10-20)."""
    _doc(case, "A-D2")["date"] = "2026-10-20"


def t08(case: Json) -> None:
    """T08: "the rise is due to flour alone": 0.862069 * 0.648 * 0.125 = 0.069828 < 0.095."""
    _claim(case, "A-C1")["required_evidence"][0]["inputs"] = ["cost_share.flour", "cost_change.flour"]


def t09(case: Json) -> None:
    """T09: shares of the price, not of the unit cost."""
    _doc(case, "A-D3")["share_basis"] = "price_at_period_start"


def t10(case: Json) -> None:
    """T10: A-D3 price block for 2025-10 declares total 5700, lines sum to 5800: |100| > 0.005 * 5700 = 28.5."""
    _doc(case, "A-D3")["integrity"][0]["declared_total"]["value"] = 5700


def t11(case: Json) -> None:
    """T11: total differs within 0.5%: lines 5800, total 5820, |20| <= 29.1 -> the document is intact."""
    _doc(case, "A-D3")["integrity"][0]["declared_total"]["value"] = 5820


def t12(case: Json) -> None:
    """T12: the total is present, the lines are not."""
    _doc(case, "A-D3")["integrity"][0]["lines"] = None


def t13(case: Json) -> None:
    """T13: an invoice of company B is attached to a claim of A."""
    _claim(case, "A-C2")["required_evidence"][0]["doc_id"] = "B-D2"


def t14(case: Json) -> None:
    """T14: October 2026 appears twice in the delivery log of B."""
    _doc(case, "B-D1")["series"]["rows"].append({"month": "2026-10", "qty": 368, "supplier": "Белая долина"})


def t15(case: Json) -> None:
    """T15: cost_pass_through has two required_evidence entries -> the case is refused (L8)."""
    _claim(case, "A-C1")["required_evidence"].append(
        {"rule": "series_change", "doc_kinds": ["invoice_series"], "aggregation": "qty_weighted_price"})


def t16(case: Json) -> None:
    """T16: B-C2 has a link (invoices B-D2, true) and a cost breakdown requirement.

    B has no cost breakdown (no_document) -> partially_supported. no_linked_document is only for a claim with no link
    at all.
    """
    _claim(case, "B-C2")["required_evidence"].append(
        {"rule": "value_match", "inputs": ["cost_change.flour"], "doc_kinds": ["cost_breakdown"]})


def t17(case: Json) -> None:
    """T17: A claims a 25% flour price rise; cost breakdown A-D3 gives 12.5%."""
    _add_claim(case, {
        "claim_id": "A-C3", "company_id": "A", "statement_id": "A-S1", "type": "cost_level", "geography": geo("A"),
        "text_ru": "Мука подорожала на 25%",
        "metric": {"name": "flour_cost_change", "unit": "ratio", "period": {"from": "2025-10", "to": "2026-10"},
                   "operator": "=", "value": D("0.25"), "tolerance": D("0.005")},
        "required_evidence": [{"rule": "value_match", "inputs": ["cost_change.flour"], "doc_kinds": ["cost_breakdown"],
                               "doc_id": "A-D3"}]})


def t18(case: Json) -> None:
    """T18: one entry true (invoices 0.125), another false (cost_change.energy 0.2 vs 0.125) -> contradicted."""
    _claim(case, "A-C2")["required_evidence"].append(
        {"rule": "value_match", "inputs": ["cost_change.energy"], "doc_kinds": ["cost_breakdown"], "doc_id": "A-D3"})


def t19(case: Json) -> None:
    """T19: claim period 2025-09..2026-09, cost breakdown for 2025-10..2026-10."""
    _claim(case, "A-C1")["metric"]["period"] = {"from": "2025-09", "to": "2026-09"}


def t20(case: Json) -> None:
    """T20: "-30%" August to August: 260/390 - 1 = -0.333333; the company's own log -> issuer_self_only."""
    _claim(case, "B-C1")["metric"]["period"] = {"from": "2025-08", "to": "2026-08"}


def t21_22(case: Json) -> None:
    """T21/T22: national market: +1.9% (about 1.9147%) and +10%."""
    for cid, v in (("M-C1", D("0.019")), ("M-C2", D("0.10"))):
        _add_claim(case, {
            "claim_id": cid, "company_id": "C", "statement_id": "C-S1", "type": "market_price_change",
            "geography": dict(COUNTRY), "text_ru": "Хлеб по стране подорожал",
            "metric": {"name": "market_price_change", "unit": "ratio", "period": {"from": "2025-10", "to": "2026-10"},
                       "operator": "=", "value": v, "tolerance": D("0.005"),
                       "product": "Хлеб пшеничный из муки 1-го сорта", "region": "national"},
            "required_evidence": [{"rule": "market_context", "doc_kinds": []}]})


def t23(case: Json) -> None:
    """T23: the flour change is written in percent (12.5, unit percent) instead of a fraction.

    Contract v0.2.2 section 3: percent is not a canonical unit, so the case is refused at load (schema error).
    """
    _doc(case, "A-D3")["fields"]["cost_change.flour"] = {"value": D("12.5"), "unit": "percent"}


def t23_canonical(case: Json) -> None:
    """T23, document defect: the flour change has a canonical unit of another kind (UZS/kg, not ratio).

    The case loads; inside A-D3 the change fields do not have one unit, so the document is defective.
    """
    _doc(case, "A-D3")["fields"]["cost_change.flour"] = {"value": D("12.5"), "unit": ASSUMED["money_unit"]}


VARIANTS: dict[str, Callable[[Json], None]] = {
    "share_total_one": v_share_total_one, "no_price_doc": v_no_price_doc, "a_c1_both_docs": v_a_c1_both_docs,
    "float_trap": v_float_trap, "share_sum_over": v_share_sum_over, "after_check": v_after_check,
    "indep_after_statement": v_indep_after_statement, "indep_after_statement_false": v_indep_after_statement_false,
    "contract": v_contract, "geo_doc": v_geo_doc, "weighted_18": v_weighted_18, "qty_missing": v_qty_missing,
    "unit_mismatch_money": v_unit_mismatch_money, "quote_trap": v_quote_trap,
    "T01": t01, "T07": t07, "T08": t08, "T09": t09, "T10": t10, "T11": t11, "T12": t12, "T13": t13, "T14": t14,
    "T15": t15, "T16": t16, "T17": t17, "T18": t18, "T19": t19, "T20": t20, "T21_22": t21_22, "T23": t23,
    "T23_canonical": t23_canonical,
}


# ---------- output ----------

_MARK = "\u0001D:"


def _tag(o: Any) -> Any:  # noqa: ANN401 - walks any JSON value
    if isinstance(o, D):
        return _MARK + str(o) + "\u0001"
    if isinstance(o, dict):
        return {k: _tag(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_tag(v) for v in o]
    return o


def dumps(case: Json) -> str:
    """JSON text of a case with Decimal numbers written as JSON numbers, not through float."""
    text = json.dumps(_tag(case), ensure_ascii=False, indent=1)
    return re.sub(r'"\\u0001D:([-0-9.Ee+]+)\\u0001"', r"\1", text) + "\n"


def _rev(o: Any) -> Any:  # noqa: ANN401 - walks any JSON value
    if isinstance(o, dict):
        return {k: _rev(o[k]) for k in reversed(list(o))}
    if isinstance(o, list):
        return [_rev(v) for v in o]
    return o


def build() -> dict[str, str]:
    """Text of every case file: {name: JSON text}."""
    out = {"base": dumps(base_case())}
    for name, fn in VARIANTS.items():
        c = copy.deepcopy(base_case())
        fn(c)
        out[name] = dumps(c)
    # N05: the same base case with CRLF and reversed key order; the case hash must be the same
    out["base_crlf_reordered"] = dumps(_rev(base_case())).replace("\n", "\r\n")
    return out


def main(argv: list[str]) -> int:
    """Write the case files, or with --check compare them with the generator."""
    files = build()
    if "--check" in argv:
        bad = [n for n, t in files.items() if not (OUT / f"{n}.json").exists()
               or (OUT / f"{n}.json").read_bytes() != t.encode("utf-8")]
        sys.stdout.write(("matches" if not bad else f"differs: {bad}") + "\n")
        return 1 if bad else 0
    OUT.mkdir(exist_ok=True)
    for n, t in files.items():
        (OUT / f"{n}.json").write_bytes(t.encode("utf-8"))
    sys.stdout.write(f"wrote {len(files)} cases to {OUT.relative_to(HERE.parents[2])}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
