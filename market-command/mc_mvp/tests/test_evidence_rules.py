"""EV rules: pass_through_bound, series_change, market_context, value origin.

Contract sections: C.4.3 + RD-4, C.4.4 + RD-2, C.4.5 + RD-1 and RD-5; value origin is the Director's extension
of 2026-12-02.
"""
from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from mc_mvp import claims_live
from mc_mvp import evidence as ev
from mc_mvp.tests.test_evidence_fixtures import (
    AUDITOR,
    JSON,
    SELF_X,
    base_case,
    claim,
    doc,
    missing_codes,
    note_codes,
    reason_codes,
    series,
    val,
    validate_ev_outputs,  # noqa: F401 - autouse: outputs are schema-checked
)

ITEMS = {"flour": ("0.648", "0.125"), "energy": ("0.12", "0.2"), "labor": ("0.14", "0.06"),
         "packaging": ("0.052", "0.05"), "rent": ("0.04", "0")}
PT_INPUTS = [f"cost_share.{k}" for k in ITEMS] + [f"cost_change.{k}" for k in ITEMS]


def pt_doc(doc_id: str = "X-D1", *, cost: str | None = "5000", price: str | None = "5800", issuer: JSON = AUDITOR,
           basis: str | None = "unit_cost_at_period_start") -> JSON:
    fields: JSON = {}
    for k, (s, c) in ITEMS.items():
        fields[f"cost_share.{k}"] = val(s, "share")
        fields[f"cost_change.{k}"] = val(c, "ratio")
    if cost is not None:
        fields["unit_cost_at_period_start"] = val(cost, "UZS/kg")
    if price is not None:
        fields["unit_price_at_period_start"] = val(price, "UZS/kg")
    d = doc(doc_id, issuer=issuer, fields=fields)
    if basis is not None:
        d["share_basis"] = basis
    return d


def pt_case(value: str = "0.10", scope: str = "full", docs: list[JSON] | None = None) -> JSON:
    case = base_case()
    case["documents"] = docs if docs is not None else [pt_doc()]
    refs = sorted(d["doc_id"] for d in case["documents"])
    case["claims"] = [claim("X-C1", ctype="cost_pass_through", op=">=", value=value, scope=scope,
                            reqs=[{"rule": "pass_through_bound", "inputs": PT_INPUTS,
                                   "doc_kinds": ["cost_breakdown"], "doc_refs": refs}])]
    return case


def run(case: JSON, claim_id: str = "X-C1") -> JSON:
    out = ev.check_claim(case, claim_id)
    assert out.get("status") in ev.STATUSES, out
    return out


# ---------- pass_through_bound

def test_pass_through_with_cost_share_in_price() -> None:
    """B = 5000/5800 x 0.116 = 0.1 >= 0.095 -> supported (auditor, before the statement)."""
    out = run(pt_case())
    ch = out["checks"][0]
    assert ch["passed"] is True
    assert ch["reason_code"] == ev.WITHIN_CLAIM
    assert ch["computed"]["value"] == Decimal("0.1")
    assert ch["computed"]["items_contribution"] == Decimal("0.116")
    assert ch["computed"]["cost_share_in_price_doc"] == "X-D1"
    assert ch["computed"]["formula"].startswith("5000 / 5800 × (0.648 × 0.125 + ")
    assert out["status"] == "supported"
    assert missing_codes(out) == ["other_cost_structure"]
    assert [s["code"] for s in out["scope_notes"]] == ["base", "pass_through_bound"]


def test_pass_through_flour_only_contradicted() -> None:
    """CASE_PACK control variant: 'the rise is due to flour alone' fails."""
    case = pt_case(value="0.10")
    for k in ("energy", "labor", "packaging", "rent"):
        case["documents"][0]["fields"][f"cost_change.{k}"] = val("0", "ratio")
    out = run(case)
    assert reason_codes(out) == [ev.OUTSIDE_CLAIM]
    assert out["status"] == "contradicted"


def test_pass_through_no_default_share_one() -> None:
    """RD-4: without unit cost and unit price -> insufficient_data; no default share 1.0 (B would be 0.116)."""
    out = run(pt_case(docs=[pt_doc(cost=None, price=None)]))
    assert reason_codes(out) == ["cost_share_in_price_missing"]
    assert out["status"] == "insufficient_data"
    assert out["documents"][0]["not_used_reason"] == "cost_share_in_price_missing"
    assert "cost_share_in_price_missing" in missing_codes(out)


def test_pass_through_cost_equals_price_is_default_one() -> None:
    out = run(pt_case(docs=[pt_doc(cost="5800", price="5800")]))
    assert reason_codes(out) == ["cost_share_in_price_missing"]
    assert out["status"] == "insufficient_data"


def test_pass_through_self_doc_without_price_ignored_auditor_decides() -> None:
    """Case A: A-D1 (company, no price) is not used; A-D3 (auditor, with price) -> supported."""
    out = run(pt_case(docs=[pt_doc("X-D1", cost=None, price=None, issuer=SELF_X), pt_doc("X-D3")]))
    assert [c["doc"]["doc_id"] for c in out["checks"]] == ["X-D3"]
    assert out["status"] == "supported"


def test_pass_through_self_only_insufficient() -> None:
    out = run(pt_case(docs=[pt_doc(issuer=SELF_X)]))
    assert out["status"] == "insufficient_data"
    assert out["status_reasons"] == ["issuer_self_only"]


@pytest.mark.parametrize("basis", [None, "price_at_period_start", "unit_cost_at_period_end", "other"])
def test_share_basis_not_unit_cost(basis: str | None) -> None:
    out = run(pt_case(docs=[pt_doc(basis=basis)]))
    assert reason_codes(out) == ["share_basis_not_unit_cost"]
    assert out["status"] == "insufficient_data"


def test_scope_partial_not_checked() -> None:
    out = run(pt_case(scope="partial"))
    assert reason_codes(out) == ["scope_partial_not_checked"]
    assert out["status"] == "insufficient_data"


def test_cost_share_out_of_range_defective() -> None:
    out = run(pt_case(docs=[pt_doc(cost="6000", price="5800")]))
    assert reason_codes(out) == ["document_defective"]
    assert out["documents"][0]["defects"] == ["cost_share_out_of_range"]


# ---------- series_change

def inv_case(  # noqa: PLR0913 - test builder, keyword-only options
        rows: list[tuple[str | None, ...]], *, value: str = "0.18", tol: str = "0.005", issuer: JSON | None = None,
             agg: str = "qty_weighted_price", kind: str = "invoice_series", ctype: str = "cost_level",
             doc_period: tuple[str, str] = ("2025-10", "2026-10")) -> JSON:
    case = base_case()
    price_unit = "UZS/kg" if kind == "invoice_series" else None
    case["documents"] = [doc("X-D2", kind=kind, issuer=issuer, period=doc_period,
                             series=series(rows, price_unit=price_unit))]
    case["claims"] = [claim("X-C1", ctype=ctype, value=value, tol=tol,
                            reqs=[{"rule": "series_change", "aggregation": agg, "doc_kinds": [kind],
                                   "doc_refs": ["X-D2"]}])]
    return case


T24_ROWS: list[tuple[str | None, ...]] = [("2025-10", "400", "4600", "A"), ("2026-10", "368", "5060", "A"),
                                         ("2026-10", "32", "5800", "B")]


def sum_case(rows: list[tuple[str | None, ...]], value: str, tol: str = "0.05", **kw: Any) -> JSON:
    return inv_case(rows, value=value, tol=tol, agg="sum_qty", kind="delivery_log", ctype="supply_volume", **kw)


def test_t24_weighted_price_contradicts_18_percent() -> None:
    """T24: weighted +11.287% against a stated 18% -> contradicted; the unweighted 18.04% appears nowhere."""
    out = run(inv_case(T24_ROWS, value="0.18"))
    ch = out["checks"][0]
    assert ch["reason_code"] == ev.OUTSIDE_CLAIM
    assert out["status"] == "contradicted"
    assert ch["computed"]["value"] == Decimal("0.1128695652")
    assert ch["computed"]["formula"] == "((368×5060 + 32×5800)/400) / ((400×4600)/400) − 1"
    assert ch["computed"]["to"]["qty_weighted_price"] == Decimal("5119.2")
    text = ev.dumps(out)
    for bad in ("18,04", "18.04", "0.1804", "5430", "0.180434"):
        assert bad not in text


def test_weighted_price_supported_case_b() -> None:
    out = run(inv_case(T24_ROWS, value="0.11"))
    assert reason_codes(out) == [ev.WITHIN_CLAIM]
    assert out["status"] == "supported"


def test_quantity_missing() -> None:
    rows: list[tuple[str | None, ...]] = [("2025-10", "400", "4600"), ("2026-10", None, "5060"),
                                          ("2026-10", "32", "5800", "B")]
    out = run(inv_case(rows))
    assert reason_codes(out) == ["quantity_missing"]
    assert out["status"] == "insufficient_data"
    assert "18,04" not in ev.dumps(out)


def test_series_point_missing() -> None:
    out = run(inv_case([("2025-10", "400", "4600"), ("2026-09", "400", "5000")]))
    assert reason_codes(out) == ["series_point_missing"]


def test_division_by_zero_weighted_and_sum() -> None:
    assert reason_codes(run(inv_case([("2025-10", "0", "4600"), ("2026-10", "400", "5000")]))) == ["division_by_zero"]
    assert reason_codes(run(sum_case([("2025-10", "0"), ("2026-10", "368")], value="-0.3"))) == ["division_by_zero"]


def test_duplicate_row_defect() -> None:
    rows: list[tuple[str | None, ...]] = [("2025-10", "400", "4600", "A"), ("2025-10", "400", "4600", "A"),
                                          ("2026-10", "368", "5060", "A")]
    out = run(inv_case(rows))
    assert reason_codes(out) == ["document_defective"]
    assert "duplicate_row" in out["documents"][0]["defects"]


B_ROWS: list[tuple[str | None, ...]] = [("2025-08", "390"), ("2025-10", "400"), ("2026-08", "260"), ("2026-10", "368")]


def test_sum_qty_case_b_contradicted_self() -> None:
    out = run(sum_case(B_ROWS, value="-0.30", issuer=SELF_X, doc_period=("2025-08", "2026-10")))
    ch = out["checks"][0]
    assert ch["computed"]["value"] == Decimal("-0.08")
    assert ch["reason_code"] == ev.OUTSIDE_CLAIM
    assert out["status"] == "contradicted"
    assert note_codes(out) == ["self_documents_only_contradicted"]
    assert [s["code"] for s in out["scope_notes"]] == ["base", "number_not_causality"]
    assert len(ch["inputs"]) == len(B_ROWS)               # the whole series is shown


def test_months_given_by_claim_not_picked() -> None:
    """August to August gives -33%, but the claim names October to October: October is used."""
    out = run(sum_case(B_ROWS, value="-0.333", tol="0.01", doc_period=("2025-08", "2026-10")))
    assert out["status"] == "contradicted"
    assert out["checks"][0]["computed"]["value"] == Decimal("-0.08")


def test_series_period_not_covering_is_period_mismatch() -> None:
    """Case C: a series 2026-01..2026-10 does not cover 2025-10..2026-10."""
    out = run(inv_case([("2026-01", "610"), ("2026-10", "655")], value="0.15", tol="0.02", agg="sum_qty",
                       kind="sales_report", ctype="demand_change", doc_period=("2026-01", "2026-10")))
    assert reason_codes(out) == ["period_mismatch"]
    assert out["status"] == "insufficient_data"


# ---------- market_context

BREAD = "Хлеб пшеничный из муки 1-го сорта"     # product name from the F5 catalog
COUNTRY = {"level": "country", "name": "Республика Узбекистан"}


def market_case(op: str = "=", value: str = "0.02", tol: str = "0.005", geography: JSON = COUNTRY,
                ctype: str = "market_price_change") -> JSON:
    case = base_case()
    case["market_context"] = {"pair_id": "bread_flour1", "window": {"start": "2025-10", "end": "2026-10"},
                              "source": "siat 1329", "role": "context_only", "geography": dict(COUNTRY)}
    c = claim("X-C1", ctype=ctype, op=op, value=value, tol=tol, geography=geography,
              reqs=[{"rule": "market_context", "doc_kinds": []}])
    c["metric"]["product"] = BREAD
    case["claims"] = [c]
    return case


class FakeF5:
    """Stand-in for claims_live.check that records the form it was called with."""

    def __init__(self, status: str, verdict: str | None = None) -> None:
        """Answer with this F5 status and verdict."""
        self.status, self.verdict = status, verdict
        self.form: JSON | None = None

    def __call__(self, form: JSON) -> JSON:
        """Record the form and return a canned F5 answer."""
        self.form = form
        out: JSON = {"status": self.status, "refusal_reason": None, "verdict": None, "recomputed": None}
        if self.status == "checked" and self.verdict is not None:
            out["verdict"] = {"id": "vrd_test", "status": self.verdict, "label_ru": claims_live.STATUS_RU[self.verdict],
                              "label_uz": claims_live.STATUS_UZ[self.verdict]}
            out["recomputed"] = {"value": Decimal("1.914720909134317"), "unit": "процент"}
        elif self.status == "refused":
            out["refusal_reason"] = "refused by F5"
        elif self.status == "error":
            out["refusal_reason"] = "engine error"
        return out


def _no_f5(form: JSON) -> JSON:
    pytest.fail(f"F5 must not be called: {form}")


@pytest.mark.parametrize(("status", "verdict", "code", "claim_status"), [
    ("checked", "supported_within_limits", ev.WITHIN_CLAIM, "supported"),
    ("checked", "refuted", ev.OUTSIDE_CLAIM, "contradicted"),
    ("checked", "non_identifiable", "f5_non_identifiable", "insufficient_data"),
    ("checked", "depends_on_reading", "f5_depends_on_reading", "insufficient_data"),
    ("refused", None, "f5_refused", "insufficient_data"),
    ("error", None, "f5_error", "insufficient_data"),
])
def test_f5_translation_table(monkeypatch: pytest.MonkeyPatch, status: str, verdict: str | None, code: str,
                              claim_status: str) -> None:
    monkeypatch.setattr(claims_live, "check", FakeF5(status, verdict))
    out = run(market_case())
    ch = out["checks"][0]
    assert ch["reason_code"] == code
    assert out["status"] == claim_status
    assert ch["f5"]["status"] == status                       # original F5 answer, unchanged (C.4.5 item 3)
    assert (ch["f5"]["verdict"] or {}).get("status") == verdict
    assert ch["f5_summary"]["verdict_status"] == verdict
    assert ch["doc"] is None
    if code == ev.OUTSIDE_CLAIM:
        assert out["contradictions"][0]["source"] == "market_f5"
    if code == ev.WITHIN_CLAIM:
        assert ch["computed"]["value"] == Decimal("0.0191472091")
    assert [s["code"] for s in out["scope_notes"]] == ["base", "market_context"]


@pytest.mark.parametrize(("op", "value", "direction", "qualifier", "magnitude"), [
    ("=", "0.02", "up", "about", "2"), ("=", "-0.05", "down", "about", "5"), ("=", "0", "same", "about", "0"),
    (">=", "0.01", "up", "at_least", "1"), ("<=", "-0.01", "down", "at_least", "1"),
])
def test_f5_form(  # noqa: PLR0913, PLR0917 - parametrized test
        monkeypatch: pytest.MonkeyPatch, op: str, value: str, direction: str, qualifier: str,
                 magnitude: str) -> None:
    fake = FakeF5("checked", "supported_within_limits")
    monkeypatch.setattr(claims_live, "check", fake)
    run(market_case(op=op, value=value))
    assert fake.form == {"product": BREAD, "period_a": "2026-10", "period_b": "2025-10", "direction": direction,
                         "qualifier": qualifier, "unit": "percent", "magnitude": magnitude, "tolerance": "0.5"}


@pytest.mark.parametrize(("op", "value"), [("<=", "0.02"), (">=", "-0.02")])
def test_f5_inexpressible(monkeypatch: pytest.MonkeyPatch, op: str, value: str) -> None:
    monkeypatch.setattr(claims_live, "check", _no_f5)
    out = run(market_case(op=op, value=value))
    assert reason_codes(out) == ["f5_inexpressible"]
    assert out["status"] == "insufficient_data"


def test_city_claim_geography_mismatch_f5_not_called(monkeypatch: pytest.MonkeyPatch) -> None:
    """Case C: a city claim against a national series is insufficient_data, not contradicted."""
    monkeypatch.setattr(claims_live, "check", _no_f5)
    out = run(market_case(value="0.10", tol="0.01", geography={"level": "city", "name": "N (fictional city)"}))
    assert reason_codes(out) == ["geography_mismatch"]
    assert out["status"] == "insufficient_data"
    assert out["contradictions"] == []
    assert missing_codes(out) == ["geography_mismatch"]


def test_purchase_price_claim_aggregate_not_disclosing(monkeypatch: pytest.MonkeyPatch) -> None:
    """market_context on a company metric (purchase price) -> aggregate_series_not_disclosing, F5 not called."""
    monkeypatch.setattr(claims_live, "check", _no_f5)
    case = market_case(ctype="cost_level")
    case["claims"][0]["metric"].pop("product")
    out = run(case)
    assert reason_codes(out) == ["aggregate_series_not_disclosing"]
    assert out["status"] == "insufficient_data"


def test_real_f5_national_bread() -> None:
    """End-to-end call of the real F5: bread nationwide +1.91% (snapshot 20261125)."""
    out = run(market_case(value="0.019", tol="0.005"))
    f5 = out["checks"][0]["f5"]
    assert f5["status"] == "checked"
    assert f5["verdict"]["status"] == "supported_within_limits"
    assert f5["verdict"]["id"].startswith("vrd_")
    assert f5["recomputed"]["value"] == Decimal("1.914720909134317")    # F5 number copied via its text
    assert ev.dumps(out)                                               # still serializable without floats
    assert reason_codes(out) == [ev.WITHIN_CLAIM]
    assert out["status"] == "supported"
    assert run(market_case(value="0.10", tol="0.01"))["status"] == "contradicted"


# ---------- value origin (Director's extension of 2026-12-02)

def test_origin_carried_unchanged_and_status_unaffected() -> None:
    plain = run(pt_case())
    case = pt_case()
    f = case["documents"][0]["fields"]["cost_share.flour"]
    f.update(source="ai_recorded", source_span="доля муки — 64,8% себестоимости", source_at=[120, 31],
             doc_ref="X-D1, p. 1, line 3")
    case["documents"][0]["fields"]["cost_change.flour"]["source"] = "manual"
    case["claims"][0]["metric"].update(source="ai_live", source_span="рост цены на 10%")
    out = run(case)
    assert out["status"] == plain["status"] == "supported"
    assert out["checks"][0]["computed"] == plain["checks"][0]["computed"]
    by_field = {x["field"]: x for x in out["checks"][0]["inputs"]}
    assert {k: by_field["cost_share.flour"][k] for k in ev.ORIGIN_KEYS} == {
        "source": "ai_recorded", "source_span": "доля муки — 64,8% себестоимости", "source_at": [120, 31],
        "doc_ref": "X-D1, p. 1, line 3"}
    assert by_field["cost_change.flour"]["source"] == "manual"
    assert "source_span" not in by_field["cost_change.flour"]
    assert "source" not in by_field["cost_share.energy"]
    assert out["metric"]["source"] == "ai_live"
    assert out["metric"]["source_span"] == "рост цены на 10%"


def test_origin_in_series_rows() -> None:
    case = inv_case(T24_ROWS, value="0.11")
    case["documents"][0]["series"]["rows"][1].update(source="ai_recorded", doc_ref="invoice 17")
    out = run(case)
    assert out["status"] == "supported"
    row = out["checks"][0]["inputs"][1]
    assert row["source"] == "ai_recorded"
    assert row["doc_ref"] == "invoice 17"


def test_quote_markup_fields_carried_unchanged() -> None:
    """ag02 quote rule: documents[].doc_sha256 and source_at ([start, length] or a list of pairs) are copied as is."""
    case = inv_case(T24_ROWS, value="0.11")
    sha = "a" * 64
    case["documents"][0]["doc_sha256"] = sha
    case["documents"][0]["series"]["rows"][1].update(source="ai_recorded", source_span="x / y",
                                                     source_at=[[5, 1], [9, 1]], doc_ref="X-D1")
    plain = run(inv_case(T24_ROWS, value="0.11"))
    out = run(case)
    assert out["status"] == plain["status"] == "supported"
    assert out["checks"][0]["inputs"][1]["source_at"] == [[5, 1], [9, 1]]
    assert out["documents"][0]["doc_sha256"] == sha


@pytest.mark.parametrize("bad", [{"source_at": [1]}, {"source_at": [-1, 3]}, {"source_at": [0, 0]},
                                 {"source_at": "0:3"}, {"doc_sha256": "ABC"}])
def test_quote_markup_fields_bad_form_refused(bad: JSON) -> None:
    case = inv_case(T24_ROWS, value="0.11")
    target = case["documents"][0] if "doc_sha256" in bad else case["documents"][0]["series"]["rows"][1]
    target.update(bad)
    assert ev.check_claim(case, "X-C1")["refusal_code"] == "schema"


def test_origin_bad_source_refused() -> None:
    case = pt_case()
    case["documents"][0]["fields"]["cost_share.flour"]["source"] = "llm"
    assert ev.load_case_data(case)["refusal_code"] == "schema"


def test_module_calls_no_ai_or_network() -> None:
    """EV is part of the deterministic core: no AI or network modules are imported."""
    tree = ast.parse(Path(ev.__file__).read_text(encoding="utf-8"))
    mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    strings = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    banned = {"anthropic", "openai", "mc_ai", "requests", "urllib", "http", "socket", "httpx"}
    assert not any(m.split(".")[0] in banned for m in mods), mods
    assert not any(s.split(".")[0] in banned for s in strings if "." in s or s in banned)



# ---------- units (contract v0.2.2)

def test_units_differing_inside_a_document_are_a_defect() -> None:
    """Director 03.12 item 1 (contract C.4.1): units that differ inside one document are a doc_integrity defect:
    unit_mismatch among the defects, integrity defective, the check is null with document_defective."""
    d = pt_doc()
    d["fields"]["unit_price_at_period_start"] = val("5800000", "UZS/t")
    out = run(pt_case(docs=[d]))
    assert out["status"] == "insufficient_data"
    assert out["documents"][0]["integrity"] == "defective"
    assert "unit_mismatch" in out["documents"][0]["defects"]
    assert reason_codes(out) == ["document_defective"]
    assert out["documents"][0]["not_used_reason"] == "document_defective"


def test_other_defects_stay_document_defective() -> None:
    d = pt_doc()
    d["date"] = "2026-10-15"
    assert reason_codes(run(pt_case(docs=[d]))) == ["document_defective"]
