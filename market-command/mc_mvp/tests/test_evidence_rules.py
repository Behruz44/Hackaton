"""EV: pass_through_bound (§C.4.3 + РД-4), series_change (§C.4.4 + РД-2), market_context (§C.4.5 + РД-1, РД-5)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from mc_mvp import claims_live
from mc_mvp import evidence as ev
from mc_mvp.tests.test_evidence_fixtures import AUDITOR, SELF_X, base_case, claim, doc, series, val, walk_strings

ITEMS = {"flour": ("0.648", "0.125"), "energy": ("0.12", "0.2"), "labor": ("0.14", "0.06"),
         "packaging": ("0.052", "0.05"), "rent": ("0.04", "0")}
PT_INPUTS = [f"cost_share.{k}" for k in ITEMS] + [f"cost_change.{k}" for k in ITEMS]


def pt_doc(doc_id="X-D1", *, cost="5000", price="5800", issuer=AUDITOR, basis="unit_cost_at_period_start", **kw):
    fields = {}
    for k, (s, c) in ITEMS.items():
        fields[f"cost_share.{k}"] = val(s, "share")
        fields[f"cost_change.{k}"] = val(c, "ratio")
    if cost is not None:
        fields["unit_cost_at_period_start"] = val(cost, "UZS/kg")
    if price is not None:
        fields["unit_price_at_period_start"] = val(price, "UZS/kg")
    d = doc(doc_id, issuer=issuer, fields=fields, **kw)
    if basis is not None:
        d["share_basis"] = basis
    return d


def pt_case(value="0.10", scope="full", docs=None):
    case = base_case()
    case["documents"] = docs if docs is not None else [pt_doc()]
    case["claims"] = [claim("X-C1", ctype="cost_pass_through", op=">=", value=value, scope=scope,
                            reqs=[{"rule": "pass_through_bound", "inputs": PT_INPUTS, "doc_kinds": ["cost_breakdown"]}])]
    return case


def run(case, claim_id="X-C1"):
    out = ev.check_claim(case, claim_id)
    assert out.get("status") in ev.STATUSES, out
    return out


# ---------- pass_through_bound

def test_pass_through_with_cost_share_in_price():
    """B = 5000/5800 × 0,116 = 0,1 ≥ 0,095 -> supported (аудитор, до заявления)."""
    out = run(pt_case())
    ch = out["checks"][0]
    assert ch["passed"] is True and ch["computed"]["value"] == Decimal("0.1")
    assert ch["computed"]["items_contribution"] == Decimal("0.116")
    assert ch["computed"]["cost_share_in_price_doc"] == "X-D1"
    assert ch["computed"]["formula"].startswith("5000 / 5800 × (0.648 × 0.125 + ")
    assert out["status"] == "supported"
    assert {"what_ru": "структура остальных затрат за тот же период",
            "why_ru": "без неё нельзя оценить, объясняют ли рост другие статьи"} in out["missing"]
    assert "пропорциональный перенос" in out["scope_note_ru"]


def test_pass_through_flour_only_contradicted():
    """Контрольный вариант CASE_PACK: «рост из-за одной муки» не проходит."""
    case = pt_case(value="0.10")
    d = case["documents"][0]
    for k in ("energy", "labor", "packaging", "rent"):
        d["fields"][f"cost_change.{k}"] = val("0", "ratio")
    out = run(case)
    assert out["checks"][0]["passed"] is False and out["status"] == "contradicted"


def test_pass_through_no_default_share_one():
    """РД-4: без себестоимости и цены единицы — insufficient_data, доля 1,0 не подставляется (B без s_cost был бы 0,116)."""
    out = run(pt_case(docs=[pt_doc(cost=None, price=None)]))
    assert [c["null_reason"] for c in out["checks"]] == ["cost_share_in_price_missing"]
    assert out["status"] == "insufficient_data"
    assert out["documents"][0]["not_used_reason"] == "cost_share_in_price_missing"
    assert any("себестоимость единицы и цена единицы" in m["what_ru"] for m in out["missing"])


def test_pass_through_cost_equals_price_is_default_one():
    out = run(pt_case(docs=[pt_doc(cost="5800", price="5800")]))
    assert out["checks"][0]["null_reason"] == "cost_share_in_price_missing"
    assert out["status"] == "insufficient_data"


def test_pass_through_self_doc_without_price_ignored_auditor_decides():
    """Кейс A: A-D1 (сама компания, без цены) не используется, A-D3 (аудитор, с ценой) — supported."""
    out = run(pt_case(docs=[pt_doc("X-D1", cost=None, price=None, issuer=SELF_X), pt_doc("X-D3")]))
    assert [c["doc"]["doc_id"] for c in out["checks"]] == ["X-D3"]
    assert out["status"] == "supported"


def test_pass_through_self_only_insufficient():
    out = run(pt_case(docs=[pt_doc(issuer=SELF_X)]))
    assert out["status"] == "insufficient_data" and out["status_reasons"] == ["issuer_self_only"]


def test_share_basis_not_unit_cost():
    for basis in (None, "price_at_period_start", "unit_cost_at_period_end", "other"):
        out = run(pt_case(docs=[pt_doc(basis=basis)]))
        assert out["checks"][0]["null_reason"] == "share_basis_not_unit_cost"
        assert out["status"] == "insufficient_data"


def test_scope_partial_not_checked():
    out = run(pt_case(scope="partial"))
    assert out["checks"][0]["null_reason"] == "scope_partial_not_checked"
    assert out["status"] == "insufficient_data"


def test_cost_share_out_of_range_defective():
    out = run(pt_case(docs=[pt_doc(cost="6000", price="5800")]))
    assert out["checks"][0]["null_reason"] == "document_defective"
    assert out["documents"][0]["defects"] == ["cost_share_out_of_range"]


# ---------- series_change

def inv_case(rows, value="0.18", tol="0.005", issuer=None, agg="qty_weighted_price", kind="invoice_series",
             ctype="cost_level", period=("2025-10", "2026-10"), doc_period=("2025-10", "2026-10")):
    case = base_case()
    price_unit = "UZS/kg" if kind == "invoice_series" else None
    case["documents"] = [doc("X-D2", kind=kind, issuer=issuer, period=doc_period,
                             series=series(rows, price_unit=price_unit))]
    case["claims"] = [claim("X-C1", ctype=ctype, value=value, tol=tol, period=period,
                            reqs=[{"rule": "series_change", "aggregation": agg, "doc_kinds": [kind]}])]
    return case


T24_ROWS = [("2025-10", "400", "4600", "A"), ("2026-10", "368", "5060", "A"), ("2026-10", "32", "5800", "B")]


def test_t24_weighted_price_contradicts_18_percent():
    """T24: взвешенная +11,287% при заявленных 18% -> contradicted; невзвешенные 18,04% нигде в выходе."""
    out = run(inv_case(T24_ROWS, value="0.18"))
    ch = out["checks"][0]
    assert ch["passed"] is False and out["status"] == "contradicted"
    assert ch["computed"]["value"] == Decimal("0.1128695652")
    assert ch["computed"]["formula"] == "((368×5060 + 32×5800)/400) / ((400×4600)/400) − 1"
    assert ch["computed"]["to"]["qty_weighted_price"] == Decimal("5119.2")
    text = ev.dumps(out)
    for bad in ("18,04", "18.04", "0.1804", "5430", "0.180434"):
        assert bad not in text


def test_weighted_price_supported_case_B():
    out = run(inv_case(T24_ROWS, value="0.11"))
    assert out["checks"][0]["passed"] is True and out["status"] == "supported"


def test_quantity_missing():
    rows = [("2025-10", "400", "4600"), ("2026-10", None, "5060"), ("2026-10", "32", "5800", "B")]
    out = run(inv_case(rows))
    assert out["checks"][0]["null_reason"] == "quantity_missing" and out["status"] == "insufficient_data"
    assert "18,04" not in ev.dumps(out)


def test_series_point_missing():
    out = run(inv_case([("2025-10", "400", "4600"), ("2026-09", "400", "5000")]))
    assert out["checks"][0]["null_reason"] == "series_point_missing"


def test_division_by_zero_weighted_and_sum():
    out = run(inv_case([("2025-10", "0", "4600"), ("2026-10", "400", "5000")]))
    assert out["checks"][0]["null_reason"] == "division_by_zero"
    out = run(inv_case([("2025-10", "0"), ("2026-10", "368")], value="-0.3", tol="0.05", agg="sum_qty",
                       kind="delivery_log", ctype="supply_volume"))
    assert out["checks"][0]["null_reason"] == "division_by_zero"


def test_duplicate_row_defect():
    rows = [("2025-10", "400", "4600", "A"), ("2025-10", "400", "4600", "A"), ("2026-10", "368", "5060", "A")]
    out = run(inv_case(rows))
    assert out["checks"][0]["null_reason"] == "document_defective"
    assert "duplicate_row" in out["documents"][0]["defects"]


def test_sum_qty_case_B_contradicted_self():
    rows = [("2025-08", "390"), ("2025-10", "400"), ("2026-08", "260"), ("2026-10", "368")]
    out = run(inv_case(rows, value="-0.30", tol="0.05", agg="sum_qty", kind="delivery_log", ctype="supply_volume",
                       issuer=SELF_X, doc_period=("2025-08", "2026-10")))
    ch = out["checks"][0]
    assert ch["computed"]["value"] == Decimal("-0.08") and ch["passed"] is False
    assert out["status"] == "contradicted"
    assert "Сверка проведена только по документам самой компании." in out["notes_ru"]
    assert "Проверено число, а не причинная связь между ним и ценой." in out["scope_note_ru"]
    assert len(ch["inputs"]) == 4                       # весь ряд показан специалисту


def test_months_given_by_claim_not_picked():
    """Август к августу даёт −33%, но утверждение названо октябрь к октябрю — считается октябрь."""
    rows = [("2025-08", "390"), ("2025-10", "400"), ("2026-08", "260"), ("2026-10", "368")]
    out = run(inv_case(rows, value="-0.333", tol="0.01", agg="sum_qty", kind="delivery_log", ctype="supply_volume",
                       doc_period=("2025-08", "2026-10")))
    assert out["status"] == "contradicted"
    assert out["checks"][0]["computed"]["value"] == Decimal("-0.08")


def test_series_period_not_covering_is_period_mismatch():
    """Кейс C: ряд 2026-01…2026-10 не покрывает 2025-10…2026-10."""
    rows = [("2026-01", "610"), ("2026-10", "655")]
    out = run(inv_case(rows, value="0.15", tol="0.02", agg="sum_qty", kind="sales_report", ctype="demand_change",
                       doc_period=("2026-01", "2026-10")))
    assert out["checks"][0]["null_reason"] == "period_mismatch" and out["status"] == "insufficient_data"


# ---------- market_context

BREAD = "Хлеб пшеничный из муки 1-го сорта"
COUNTRY = {"level": "country", "name": "Республика Узбекистан"}


def market_case(op="=", value="0.02", tol="0.005", geography=COUNTRY, ctype="market_price_change"):
    case = base_case()
    case["market_context"] = {"pair_id": "bread_flour1", "window": {"start": "2025-10", "end": "2026-10"},
                              "source": "siat 1329", "role": "context_only", "geography": dict(COUNTRY)}
    reqs = [{"rule": "market_context", "doc_kinds": []}]
    extra = {"metric_product": BREAD}
    c = claim("X-C1", ctype=ctype, op=op, value=value, tol=tol, geography=geography, reqs=reqs)
    c["metric"]["product"] = extra["metric_product"]
    case["claims"] = [c]
    return case


def fake_f5(status, verdict=None, value=Decimal("1.914720909134317")):
    def check(form):
        fake_f5.form = form
        out = {"status": status, "refusal_reason": "отказ F5" if status == "refused" else None,
               "verdict": None, "recomputed": None}
        if status == "checked":
            out["verdict"] = {"id": "vrd_test", "status": verdict, "label_ru": claims_live.STATUS_RU[verdict],
                              "label_uz": claims_live.STATUS_UZ[verdict]}
            out["recomputed"] = {"value": value, "unit": "процент"}
        if status == "error":
            out["refusal_reason"] = "внутренняя ошибка движка"
        return out
    return check


@pytest.mark.parametrize("status,verdict,passed,reason,claim_status", [
    ("checked", "supported_within_limits", True, None, "supported"),
    ("checked", "refuted", False, None, "contradicted"),
    ("checked", "non_identifiable", None, "f5_non_identifiable", "insufficient_data"),
    ("checked", "depends_on_reading", None, "f5_depends_on_reading", "insufficient_data"),
    ("refused", None, None, "f5_refused", "insufficient_data"),
    ("error", None, None, "f5_error", "insufficient_data"),
])
def test_f5_translation_table(monkeypatch, status, verdict, passed, reason, claim_status):
    monkeypatch.setattr(claims_live, "check", fake_f5(status, verdict))
    out = run(market_case())
    ch = out["checks"][0]
    assert ch["passed"] is passed and ch["null_reason"] == reason and out["status"] == claim_status
    assert ch["f5"]["status"] == status and ch["f5"]["verdict_status"] == verdict
    assert ch["doc"] is None
    if passed is False:
        assert out["contradictions"][0]["source"] == "market_f5"
        assert out["status_label_ru"] == "Число расходится с рыночными данными снимка"
    if passed is True:
        assert out["status_label_ru"] == "Подтверждается рыночными данными снимка"
        assert ch["computed"]["value"] == Decimal("0.0191472091")
    assert "дата заявления компании не учитывается" in out["scope_note_ru"]


@pytest.mark.parametrize("op,value,direction,qualifier,magnitude", [
    ("=", "0.02", "up", "about", "2"), ("=", "-0.05", "down", "about", "5"), ("=", "0", "same", "about", "0"),
    (">=", "0.01", "up", "at_least", "1"), ("<=", "-0.01", "down", "at_least", "1"),
])
def test_f5_form(monkeypatch, op, value, direction, qualifier, magnitude):
    monkeypatch.setattr(claims_live, "check", fake_f5("checked", "supported_within_limits"))
    run(market_case(op=op, value=value))
    assert fake_f5.form == {"product": BREAD, "period_a": "2026-10", "period_b": "2025-10", "direction": direction,
                            "qualifier": qualifier, "unit": "percent", "magnitude": magnitude, "tolerance": "0.5"}


@pytest.mark.parametrize("op,value", [("<=", "0.02"), (">=", "-0.02")])
def test_f5_inexpressible(monkeypatch, op, value):
    monkeypatch.setattr(claims_live, "check", lambda form: pytest.fail("F5 не должна вызываться"))
    out = run(market_case(op=op, value=value))
    assert out["checks"][0]["null_reason"] == "f5_inexpressible" and out["status"] == "insufficient_data"


def test_city_claim_geography_mismatch_f5_not_called(monkeypatch):
    """Кейс C: город против ряда по стране — не «противоречит», а insufficient_data."""
    monkeypatch.setattr(claims_live, "check", lambda form: pytest.fail("F5 не должна вызываться"))
    out = run(market_case(value="0.10", tol="0.01", geography={"level": "city", "name": "«Н» (условный город)"}))
    ch = out["checks"][0]
    assert ch["null_reason"] == "geography_mismatch" and out["status"] == "insufficient_data"
    assert "агрегированный ряд" in ch["reason_ru"]
    assert out["contradictions"] == []


def test_purchase_price_claim_aggregate_not_disclosing(monkeypatch):
    """market_context у показателя компании (закупочная цена) — aggregate_series_not_disclosing, F5 не вызывается."""
    monkeypatch.setattr(claims_live, "check", lambda form: pytest.fail("F5 не должна вызываться"))
    case = market_case(ctype="cost_level")
    case["claims"][0]["metric"].pop("product")
    out = run(case)
    assert out["checks"][0]["null_reason"] == "aggregate_series_not_disclosing"
    assert out["status"] == "insufficient_data"


def test_real_f5_national_bread():
    """Сквозной вызов настоящей F5: хлеб по стране +1,91% (снимок 20261125)."""
    out = run(market_case(value="0.019", tol="0.005"))
    ch = out["checks"][0]
    assert ch["f5"]["status"] == "checked" and ch["passed"] is True and out["status"] == "supported"
    out = run(market_case(value="0.10", tol="0.01"))
    assert out["status"] == "contradicted"
    assert all(not isinstance(s, bytes) for s in walk_strings(out))


# ---------- происхождение значений (расширение v0.2.1, решение Директора 02.12)

def test_origin_carried_unchanged_and_status_unaffected():
    plain = run(pt_case())
    case = pt_case()
    f = case["documents"][0]["fields"]["cost_share.flour"]
    f.update(source="ai_recorded", source_span="доля муки — 64,8% себестоимости", doc_ref="X-D1, стр. 1, строка 3")
    case["documents"][0]["fields"]["cost_change.flour"]["source"] = "manual"
    case["claims"][0]["metric"].update(source="ai_live", source_span="рост цены на 10%")
    out = run(case)
    assert out["status"] == plain["status"] == "supported"
    assert out["checks"][0]["computed"] == plain["checks"][0]["computed"]
    by_field = {x["field"]: x for x in out["checks"][0]["inputs"]}
    assert {k: by_field["cost_share.flour"][k] for k in ev.ORIGIN_KEYS} == {
        "source": "ai_recorded", "source_span": "доля муки — 64,8% себестоимости", "doc_ref": "X-D1, стр. 1, строка 3"}
    assert by_field["cost_change.flour"]["source"] == "manual" and "source_span" not in by_field["cost_change.flour"]
    assert "source" not in by_field["cost_share.energy"]
    assert out["metric"]["source"] == "ai_live" and out["metric"]["source_span"] == "рост цены на 10%"


def test_origin_in_series_rows():
    case = inv_case(T24_ROWS, value="0.11")
    case["documents"][0]["series"]["rows"][1].update(source="ai_recorded", doc_ref="счёт 17")
    out = run(case)
    assert out["status"] == "supported"
    assert out["checks"][0]["inputs"][1]["source"] == "ai_recorded" and out["checks"][0]["inputs"][1]["doc_ref"] == "счёт 17"


def test_origin_bad_source_refused():
    case = pt_case()
    case["documents"][0]["fields"]["cost_share.flour"]["source"] = "llm"
    assert ev.load_case_data(case)["refusal_code"] == "schema"


def test_module_calls_no_ai():
    """EV — детерминированное ядро: в модуле нет обращений к ИИ и сети."""
    import ast
    tree = ast.parse(open(ev.__file__, encoding="utf-8").read())
    mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any(m.split(".")[0] in {"anthropic", "openai", "mc_ai", "requests", "urllib", "http", "socket"}
                   for m in mods), mods
