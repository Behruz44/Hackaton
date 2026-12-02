"""ag04: генератор входных кейсов EV v0.2.1 для приёмочных и граничных тестов (только стандартная библиотека).

Источник данных — docs/case_design/CASE_PACK.md (версия ag05 под v0.2.1, ветка ag05/demo 95aeb22) и контракт
docs/ev/EV_CONTRACT_v0.2.1.md. Код EV (mc_mvp/evidence.py) не читался.

    python trials/ev/v021/build_cases.py          # пишет trials/ev/v021/cases/*.json
    python trials/ev/v021/build_cases.py --check  # код 1, если файлы в репозитории отличаются от генератора

Числа пишутся в JSON текстом Decimal (как в CASE_PACK), без перехода через float.
Имена полей, которых нет в контракте, — в ASSUMED (см. README.md, раздел «Допущения»).
"""
from __future__ import annotations

import copy
import json
import re
import sys
from decimal import Decimal as D
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "cases"

# Имена, которых в контракте v0.2.1 нет (§C.11.1 не называет поля себестоимости и цены единицы, §C.12.2 — поля
# периода действия договора кроме valid_from/valid_to). Если у ag01 другие имена — меняется только эта таблица.
ASSUMED = {
    "unit_cost": "unit_cost",      # себестоимость единицы на начало периода (сум/кг), §C.11.1 п. 1
    "unit_price": "unit_price",    # цена единицы на начало периода (сум/кг), §C.11.1 п. 1
    "money_unit": "sum/kg",
    "qty_unit": "t",
}

COUNTRY = {"level": "country", "name": "Республика Узбекистан"}
NAMES = {"A": "Оранжевый зонт", "B": "Медный компас", "C": "Синий маяк"}


def geo(cid: str) -> dict:
    return {"level": "company", "name": NAMES[cid]}


def issuer(kind: str, name: str) -> dict:
    return {"type": kind, "name": name}


ITEMS = ["flour", "energy", "labor", "packaging", "rent"]
A_SHARE = {"flour": D("0.648"), "energy": D("0.12"), "labor": D("0.14"), "packaging": D("0.052"), "rent": D("0.04")}
A_CHANGE = {"flour": D("0.125"), "energy": D("0.2"), "labor": D("0.06"), "packaging": D("0.05"), "rent": D("0")}
A_COST_START = {"flour": 3240, "energy": 600, "labor": 700, "packaging": 260, "rent": 200}
A_COST_END = {"flour": 3645, "energy": 720, "labor": 742, "packaging": 273, "rent": 200}
LABEL = {"flour": "мука", "energy": "газ и электроэнергия", "labor": "оплата труда",
         "packaging": "упаковка и прочее", "rent": "аренда и амортизация", "markup": "наценка"}
A_INPUTS = [f"cost_share.{i}" for i in ITEMS] + [f"cost_change.{i}" for i in ITEMS]


def cost_fields(shares: dict, changes: dict) -> dict:
    f = {f"cost_share.{k}": {"value": v, "unit": "share"} for k, v in shares.items()}
    f.update({f"cost_change.{k}": {"value": v, "unit": "ratio"} for k, v in changes.items()})
    return f


def block(block_id: str, lines: dict, total) -> dict:
    mu = ASSUMED["money_unit"]
    return {"block_id": block_id, "declared_total": {"value": total, "unit": mu},
            "lines": [{"label_ru": LABEL[k], "value": v, "unit": mu} for k, v in lines.items()]}


def rows(qty_by_month: list[tuple], supplier: str | None = None) -> list[dict]:
    out = []
    for r in qty_by_month:
        row = {"month": r[0], "qty": r[1]}
        if len(r) > 2:
            row["price"] = r[2]
        if supplier or len(r) > 3:
            row["supplier"] = r[3] if len(r) > 3 else supplier
        out.append(row)
    return out


def base_case() -> dict:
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

    def doc(doc_id, cid, kind, date, iss, period, **kw):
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

    def metric(name, op, v, t, period=p_full, **kw):
        return {"name": name, "unit": "ratio", "period": dict(period), "operator": op, "value": v, "tolerance": t, **kw}

    claims = [
        {"claim_id": "A-C1", "company_id": "A", "statement_id": "A-S1", "type": "cost_pass_through", "scope": "full",
         "geography": geo("A"), "text_ru": "Рост цены на 10% объясняется ростом себестоимости",
         "metric": metric("price_change_explained_by_cost", ">=", D("0.10"), D("0.005")),
         # doc_id: калькуляция с себестоимостью и ценой единицы (s_cost, §C.11.1). Почему не оба документа — README, Н1.
         "required_evidence": [{"rule": "pass_through_bound", "inputs": list(A_INPUTS), "doc_kinds": ["cost_breakdown"],
                                "doc_id": "A-D3"}]},
        {"claim_id": "A-C2", "company_id": "A", "statement_id": "A-S1", "type": "cost_level",
         "geography": geo("A"), "text_ru": "Мука подорожала на 12,5%",
         "metric": metric("flour_purchase_price_change", "=", D("0.125"), D("0.005")),
         "required_evidence": [{"rule": "series_change", "doc_kinds": ["invoice_series"],
                                "aggregation": "qty_weighted_price"}]},
        {"claim_id": "B-C1", "company_id": "B", "statement_id": "B-S1", "type": "supply_volume",
         "geography": geo("B"), "text_ru": "Поставки сократились на 30%",
         "metric": metric("flour_supply_volume_change", "=", D("-0.30"), D("0.05")),
         "required_evidence": [{"rule": "series_change", "doc_kinds": ["delivery_log"], "aggregation": "sum_qty"}]},
        {"claim_id": "B-C2", "company_id": "B", "statement_id": "B-S1", "type": "cost_level",
         "geography": geo("B"), "text_ru": "Мука в среднем подорожала примерно на 11%",
         "metric": metric("flour_purchase_price_change", "=", D("0.11"), D("0.005")),
         "required_evidence": [{"rule": "series_change", "doc_kinds": ["invoice_series"],
                                "aggregation": "qty_weighted_price"}]},
        {"claim_id": "C-C1", "company_id": "C", "statement_id": "C-S1", "type": "demand_change",
         "geography": geo("C"), "text_ru": "Спрос за год вырос на 15%",
         "metric": metric("sales_volume_change", "=", D("0.15"), D("0.02")),
         "required_evidence": [{"rule": "series_change", "doc_kinds": ["sales_report"], "aggregation": "sum_qty"}]},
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


# ---------- варианты: (имя, функция правки) ----------

def _doc(case, doc_id):
    return next(d for d in case["documents"] if d["doc_id"] == doc_id)


def _claim(case, claim_id):
    return next(c for c in case["claims"] if c["claim_id"] == claim_id)


def _add_claim(case, claim):
    case["claims"].append(claim)


def v_share_total_one(case):
    """доля 1,0 из строки «итого», документа с себестоимостью и ценой единицы нет (§C.11.1 п. 3–4)."""
    case["documents"].append({
        "doc_id": "A-D4", "company_id": "A", "kind": "cost_breakdown", "date": "2026-11-10", "synthetic": True,
        "issuer": issuer("independent", "аудиторская организация «Прозрачный квадрат»"), "geography": geo("A"),
        "period": {"from": "2025-10", "to": "2026-10"}, "share_basis": "unit_cost_at_period_start",
        "fields": {"cost_share.total": {"value": D("1.0"), "unit": "share"},
                   "cost_change.total": {"value": D("0.116"), "unit": "ratio"}},
        "integrity": []})
    _claim(case, "A-C1")["required_evidence"] = [{"rule": "pass_through_bound", "doc_kinds": ["cost_breakdown"],
                                                  "inputs": ["cost_share.total", "cost_change.total"], "doc_id": "A-D4"}]


def v_no_price_doc(case):
    """A-C1 только по калькуляции A-D1: цены единицы нет (§C.11.1 п. 3)."""
    _claim(case, "A-C1")["required_evidence"][0]["doc_id"] = "A-D1"


def v_a_c1_both_docs(case):
    """A-C1 без doc_id: отбираются A-D1 (без цены) и A-D3 — неоднозначность контракта, README Н1."""
    del _claim(case, "A-C1")["required_evidence"][0]["doc_id"]


def v_float_trap(case):
    """Доли 0,34 + 0,56 + 0,10 = 1 ровно; сложение float подряд даёт 1.0000000000000002 (§C.12.3)."""
    d = _doc(case, "A-D3")
    shares = {"flour": D("0.34"), "energy": D("0.56"), "labor": D("0.10")}
    changes = {"flour": D("0.2"), "energy": D("0.1"), "labor": D("0")}
    f = cost_fields(shares, changes)
    f[ASSUMED["unit_cost"]] = {"value": 5000, "unit": ASSUMED["money_unit"]}
    f[ASSUMED["unit_price"]] = {"value": 5800, "unit": ASSUMED["money_unit"]}
    d["fields"] = f
    d["integrity"] = []
    _claim(case, "A-C1")["required_evidence"][0]["inputs"] = (
        [f"cost_share.{k}" for k in shares] + [f"cost_change.{k}" for k in shares])


def v_share_sum_over(case):
    """Контроль к ловушке: доли 0,648 + 0,12 + 0,14 + 0,052 + 0,041 = 1,001 > 1 → share_sum_exceeds_one."""
    _doc(case, "A-D3")["fields"]["cost_share.rent"]["value"] = D("0.041")


def v_after_check(case):
    """Счета A-D2 датированы позже даты проверки 2026-11-25."""
    _doc(case, "A-D2")["date"] = "2026-11-30"


def v_indep_after_statement(case):
    """Счета мельницы (counterparty) выпущены 2026-11-20, после заявления A-S1 (2026-11-12), до проверки."""
    _doc(case, "A-D2")["date"] = "2026-11-20"


def v_indep_after_statement_false(case):
    """Тот же поздний документ, но заявлено 20% вместо 12,5% → contradicted (§C.12.1 п. 4)."""
    v_indep_after_statement(case)
    _claim(case, "A-C2")["metric"]["value"] = D("0.20")


def v_contract(case):
    """Договор: подписан до конца периода (2025-09-20), период = период утверждения; утверждение о факте поставки."""
    case["documents"].append({
        "doc_id": "B-D4", "company_id": "B", "kind": "supply_contract", "date": "2025-09-20", "synthetic": True,
        "issuer": issuer("counterparty", "«Белая долина»"), "geography": geo("B"),
        "period": {"from": "2025-10", "to": "2026-10"}, "valid_from": "2025-10", "valid_to": "2026-10",
        "fields": {"supply_change.flour": {"value": D("-0.30"), "unit": "ratio"}}, "integrity": []})
    _add_claim(case, {
        "claim_id": "B-C3", "company_id": "B", "statement_id": "B-S1", "type": "supply_volume", "geography": geo("B"),
        "text_ru": "Поставки сократились на 30%",
        "metric": {"name": "flour_supply_volume_change", "unit": "ratio", "period": {"from": "2025-10", "to": "2026-10"},
                   "operator": "=", "value": D("-0.30"), "tolerance": D("0.05")},
        "required_evidence": [{"rule": "value_match", "inputs": ["supply_change.flour"], "doc_kinds": ["supply_contract"],
                               "doc_id": "B-D4"}]})


def v_geo_doc(case):
    """Счета A-D2 относятся к другой географии (город «Н»), утверждение A-C2 — к компании A."""
    _doc(case, "A-D2")["geography"] = {"level": "city", "name": "Н"}


def v_weighted_18(case):
    """T24: B заявляет +18%; взвешенно 0,112870, невзвешенно (5060+5800)/2 = 5430 → 0,180435."""
    _add_claim(case, {
        "claim_id": "B-C4", "company_id": "B", "statement_id": "B-S1", "type": "cost_level", "geography": geo("B"),
        "text_ru": "Мука в среднем подорожала на 18%",
        "metric": {"name": "flour_purchase_price_change", "unit": "ratio", "period": {"from": "2025-10", "to": "2026-10"},
                   "operator": "=", "value": D("0.18"), "tolerance": D("0.005")},
        "required_evidence": [{"rule": "series_change", "doc_kinds": ["invoice_series"],
                               "aggregation": "qty_weighted_price"}]})


def v_qty_missing(case):
    """У строки 2026-10 «Полевой циркуль» нет количества → quantity_missing, без невзвешенной замены."""
    _doc(case, "B-D2")["series"]["rows"][2]["qty"] = None


def v_quote_trap(case):
    """Слова компании с запрещёнными основами: в выход EV не копируются (§C.8, FORK-QUOTE)."""
    for s in case["statements"]:
        s["text_ru"] += " Никакого сговора и нарушений нет, нашей вины нет, это не картель."
    for c in case["claims"]:
        c["text_ru"] += " (сговора нет, нарушения нет)"


# --- старые тесты наблюдателя T01–T25, переписанные на этот кейс по v0.2.1 ---

def t01(case):
    """T01: калькуляция самой компании с себестоимостью и ценой → true, но issuer_self_only."""
    d = _doc(case, "A-D1")
    d["fields"][ASSUMED["unit_cost"]] = {"value": 5000, "unit": ASSUMED["money_unit"]}
    d["fields"][ASSUMED["unit_price"]] = {"value": 5800, "unit": ASSUMED["money_unit"]}
    _claim(case, "A-C1")["required_evidence"][0]["doc_id"] = "A-D1"


def t07(case):
    """T07/T25: счета датированы внутри последнего месяца периода (2026-10-20)."""
    _doc(case, "A-D2")["date"] = "2026-10-20"


def t08(case):
    """T08: «рост из-за одной муки»: 0,862069 × 0,648 × 0,125 = 0,069828 < 0,095."""
    _claim(case, "A-C1")["required_evidence"][0]["inputs"] = ["cost_share.flour", "cost_change.flour"]


def t09(case):
    """T09: доли от цены, а не от себестоимости."""
    _doc(case, "A-D3")["share_basis"] = "price_at_period_start"


def t10(case):
    """T10: в блоке цены A-D3 за 2025-10 заявлен итог 5 700 при сумме строк 5 800: |100| > 0,005 × 5 700 = 28,5."""
    _doc(case, "A-D3")["integrity"][0]["declared_total"]["value"] = 5700


def t11(case):
    """T11: расхождение итога в пределах 0,5%: строки 5 800, итог 5 820, |20| ≤ 29,1 → документ целостен."""
    _doc(case, "A-D3")["integrity"][0]["declared_total"]["value"] = 5820


def t12(case):
    """T12: итог есть, строк нет."""
    _doc(case, "A-D3")["integrity"][0]["lines"] = None


def t13(case):
    """T13: к утверждению A приложен счёт компании B."""
    _claim(case, "A-C2")["required_evidence"][0]["doc_id"] = "B-D2"


def t14(case):
    """T14: октябрь 2026 в журнале поставок B записан дважды."""
    _doc(case, "B-D1")["series"]["rows"].append({"month": "2026-10", "qty": 368, "supplier": "Белая долина"})


def t15(case):
    """T15: у cost_pass_through две записи required_evidence → кейс отвергается (L8)."""
    _claim(case, "A-C1")["required_evidence"].append(
        {"rule": "series_change", "doc_kinds": ["invoice_series"], "aggregation": "qty_weighted_price"})


def t16(case):
    """T16: B-C2 — счета (true) + калькуляция B, которой нет (no_document) → partially_supported."""
    _claim(case, "B-C2")["required_evidence"].append(
        {"rule": "value_match", "inputs": ["cost_change.flour"], "doc_kinds": ["cost_breakdown"]})


def t17(case):
    """T17: A заявляет рост цены муки 25%, обе калькуляции дают 12,5%."""
    _add_claim(case, {
        "claim_id": "A-C3", "company_id": "A", "statement_id": "A-S1", "type": "cost_level", "geography": geo("A"),
        "text_ru": "Мука подорожала на 25%",
        "metric": {"name": "flour_cost_change", "unit": "ratio", "period": {"from": "2025-10", "to": "2026-10"},
                   "operator": "=", "value": D("0.25"), "tolerance": D("0.005")},
        "required_evidence": [{"rule": "value_match", "inputs": ["cost_change.flour"], "doc_kinds": ["cost_breakdown"]}]})


def t18(case):
    """T18: одна запись true (счета 0,125), другая false (cost_change.energy 0,2 против 0,125) → contradicted."""
    _claim(case, "A-C2")["required_evidence"].append(
        {"rule": "value_match", "inputs": ["cost_change.energy"], "doc_kinds": ["cost_breakdown"], "doc_id": "A-D3"})


def t19(case):
    """T19: период утверждения 2025-09…2026-09, калькуляция за 2025-10…2026-10."""
    _claim(case, "A-C1")["metric"]["period"] = {"from": "2025-09", "to": "2026-09"}


def t20(case):
    """T20: «−30%» август к августу: 260/390 − 1 = −0,333333; журнал самой компании → issuer_self_only."""
    _claim(case, "B-C1")["metric"]["period"] = {"from": "2025-08", "to": "2026-08"}


def t21_22(case):
    """T21/T22: рынок по стране: +1,9% (около 1,9147%) и +10%."""
    for cid, v in (("M-C1", D("0.019")), ("M-C2", D("0.10"))):
        _add_claim(case, {
            "claim_id": cid, "company_id": "C", "statement_id": "C-S1", "type": "market_price_change",
            "geography": dict(COUNTRY), "text_ru": "Хлеб по стране подорожал",
            "metric": {"name": "market_price_change", "unit": "ratio", "period": {"from": "2025-10", "to": "2026-10"},
                       "operator": "=", "value": v, "tolerance": D("0.005"),
                       "product": "Хлеб пшеничный из муки 1-го сорта", "region": "national"},
            "required_evidence": [{"rule": "market_context", "doc_kinds": []}]})


def t23(case):
    """T23: изменение муки записано в процентах (12,5, unit percent) вместо долей."""
    _doc(case, "A-D3")["fields"]["cost_change.flour"] = {"value": D("12.5"), "unit": "percent"}


VARIANTS = {
    "share_total_one": v_share_total_one, "no_price_doc": v_no_price_doc, "a_c1_both_docs": v_a_c1_both_docs,
    "float_trap": v_float_trap, "share_sum_over": v_share_sum_over, "after_check": v_after_check,
    "indep_after_statement": v_indep_after_statement, "indep_after_statement_false": v_indep_after_statement_false,
    "contract": v_contract, "geo_doc": v_geo_doc, "weighted_18": v_weighted_18, "qty_missing": v_qty_missing,
    "quote_trap": v_quote_trap,
    "T01": t01, "T07": t07, "T08": t08, "T09": t09, "T10": t10, "T11": t11, "T12": t12, "T13": t13, "T14": t14,
    "T15": t15, "T16": t16, "T17": t17, "T18": t18, "T19": t19, "T20": t20, "T21_22": t21_22, "T23": t23,
}


# ---------- запись ----------

_MARK = "\u0001D:"


def _tag(o):
    if isinstance(o, D):
        return _MARK + str(o) + "\u0001"
    if isinstance(o, dict):
        return {k: _tag(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_tag(v) for v in o]
    return o


def dumps(case: dict) -> str:
    text = json.dumps(_tag(case), ensure_ascii=False, indent=1)
    return re.sub(r'"\\u0001D:([-0-9.Ee+]+)\\u0001"', r"\1", text) + "\n"


def build() -> dict[str, str]:
    out = {"base": dumps(base_case())}
    for name, fn in VARIANTS.items():
        c = copy.deepcopy(base_case())
        fn(c)
        out[name] = dumps(c)
    # N05: тот же базовый кейс с CRLF и обратным порядком ключей — хеш кейса должен совпасть
    def rev(o):
        if isinstance(o, dict):
            return {k: rev(o[k]) for k in reversed(list(o))}
        if isinstance(o, list):
            return [rev(v) for v in o]
        return o
    out["base_crlf_reordered"] = dumps(rev(base_case())).replace("\n", "\r\n")
    return out


def main(argv: list[str]) -> int:
    files = build()
    if "--check" in argv:
        bad = [n for n, t in files.items() if not (OUT / f"{n}.json").exists()
               or (OUT / f"{n}.json").read_bytes() != t.encode("utf-8")]
        print("совпадает" if not bad else f"отличается: {bad}")
        return 1 if bad else 0
    OUT.mkdir(exist_ok=True)
    for n, t in files.items():
        (OUT / f"{n}.json").write_bytes(t.encode("utf-8"))
    print(f"записано {len(files)} кейсов в {OUT.relative_to(HERE.parents[2])}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
