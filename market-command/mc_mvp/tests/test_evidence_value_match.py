"""EV: value_match (§C.4.2), отбор документов (§C.4.0), статусы и фильтры (§C.5, §C.12.1, §C.12.2, §C.11.2 п.5)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from mc_mvp import evidence as ev
from mc_mvp.tests.test_evidence_fixtures import AUDITOR, SELF_X, base_case, claim, doc, val


def run(case, claim_id="X-C1"):
    out = ev.check_claim(case, claim_id)
    assert out.get("status") in ("supported", "partially_supported", "contradicted", "insufficient_data"), out
    return out


def with_value(x, op="=", value="0.125", tol="0.005", issuer=None):
    case = base_case()
    case["documents"][0]["fields"]["cost_change.flour"] = val(x, "ratio")
    if issuer:
        case["documents"][0]["issuer"] = issuer
    case["claims"][0] = claim("X-C1", op=op, value=value, tol=tol)
    return case


@pytest.mark.parametrize("x,op,value,passed", [
    ("0.13", "=", "0.125", True),      # граница |x − v| = t включительно
    ("0.12", "=", "0.125", True),
    ("0.1300001", "=", "0.125", False),
    ("0.12", ">=", "0.125", True),     # x ≥ v − t
    ("0.1199", ">=", "0.125", False),
    ("0.13", "<=", "0.125", True),     # x ≤ v + t
    ("0.1301", "<=", "0.125", False),
])
def test_value_match_table(x, op, value, passed):
    out = run(with_value(x, op, value))
    ch = out["checks"][0]
    assert ch["rule"] == "value_match" and ch["passed"] is passed and ch["null_reason"] is None
    assert out["status"] == ("supported" if passed else "contradicted")
    assert ch["computed"]["value"] == Decimal(x)


def test_expected_block():
    out = run(with_value("0.125", "=", "0.125"))
    assert out["checks"][0]["expected"] == {"operator": "in", "value": [Decimal("0.12"), Decimal("0.13")],
                                           "from": "claim.metric.value ± tolerance"}
    out = run(with_value("0.125", ">=", "0.125"))
    assert out["checks"][0]["expected"]["value"] == Decimal("0.12")


def test_contradicted_has_contradiction():
    out = run(with_value("0.05"))
    assert out["status"] == "contradicted"
    assert out["contradictions"] == [{"requirement_index": 0, "claim_field": "metric.value", "stated": Decimal("0.125"),
                                      "computed": Decimal("0.05"), "docs": ["X-D1"], "source": "document"}]
    assert out["status_label_ru"] == "Число расходится с приложенными документами"


def test_supported_counterparty_before_statement():
    out = run(with_value("0.125"))
    assert out["status"] == "supported" and out["status_reasons"] == []
    assert out["contradictions"] == [] and out["notes_ru"] == []
    assert out["documents"][0]["used"] is True and out["documents"][0]["issued_after_statement"] is False


def test_source_filter_self_only_true_is_insufficient():
    out = run(with_value("0.125", issuer=SELF_X))
    assert out["status"] == "insufficient_data" and out["status_reasons"] == ["issuer_self_only"]
    assert any("контрагента" in m["what_ru"] for m in out["missing"])


def test_source_filter_self_false_stays_contradicted():
    out = run(with_value("0.05", issuer=SELF_X))
    assert out["status"] == "contradicted"
    assert "Сверка проведена только по документам самой компании." in out["notes_ru"]


def test_independent_after_statement_partially_supported():
    """§C.12.1 п.3: все независимые документы позже заявления — не выше partially_supported с пометкой."""
    case = with_value("0.125", issuer=AUDITOR)
    case["statements"][0]["date"] = "2026-11-01"
    out = run(case)
    assert out["status"] == "partially_supported"
    assert out["status_reasons"] == ["independent_confirmation_after_statement"]
    assert "Подтверждение выпущено после заявления." in out["notes_ru"]
    assert out["documents"][0]["issued_after_statement"] is True
    assert any(n.startswith("Документ X-D1 выпущен после заявления") for n in out["notes_ru"])


def test_independent_before_statement_supported_even_with_later_self_doc():
    case = with_value("0.125", issuer=AUDITOR)
    case["documents"].append(doc("X-D2", issuer=SELF_X, date="2026-11-20",
                                 fields={"cost_change.flour": val("0.125", "ratio")}))
    out = run(case)
    assert out["status"] == "supported"
    assert [d["doc_id"] for d in out["documents"]] == ["X-D1", "X-D2"]


def test_false_on_post_statement_doc_contradicted():
    case = with_value("0.05", issuer=AUDITOR)
    case["statements"][0]["date"] = "2026-11-01"
    assert run(case)["status"] == "contradicted"


def test_true_and_false_documents_inconsistent():
    case = with_value("0.125")
    case["documents"].append(doc("X-D2", fields={"cost_change.flour": val("0.2", "ratio")}))
    out = run(case)
    assert out["status"] == "contradicted"
    assert out["inconsistent_documents"] == [{"requirement_index": 0, "docs_true": ["X-D1"], "docs_false": ["X-D2"]}]


# ---------- проверки без вердикта (null) -> insufficient_data

def _null_reason(case):
    out = run(case)
    assert out["status"] == "insufficient_data"
    assert out["missing"], "insufficient_data => missing не пуст"
    assert out["contradictions"] == []
    return [ch["null_reason"] for ch in out["checks"]], out


def test_no_document():
    case = base_case()
    case["documents"] = []
    reasons, out = _null_reason(case)
    assert reasons == ["no_document"] and out["checks"][0]["doc"] is None
    assert out["documents"] == []


def test_missing_field():
    case = base_case()
    case["documents"][0]["fields"] = {"cost_change.gas": val("0.2", "ratio")}
    reasons, out = _null_reason(case)
    assert reasons == ["missing_field"]
    assert out["documents"][0]["used"] is False and out["documents"][0]["not_used_reason"] == "missing_field"


def test_period_mismatch():
    case = base_case()
    case["documents"][0]["period"] = {"from": "2025-11", "to": "2026-10"}
    reasons, _ = _null_reason(case)
    assert reasons == ["period_mismatch"]


def test_wrong_company_by_doc_id():
    case = base_case()
    case["companies"].append({"company_id": "Y", "name_ru": "Y", "synthetic": True})
    case["documents"].append(doc("Y-D1", company="Y", fields={"cost_change.flour": val("0.125", "ratio")}))
    case["claims"][0]["required_evidence"][0]["doc_id"] = "Y-D1"
    reasons, _ = _null_reason(case)
    assert reasons == ["wrong_company"]


def test_other_company_doc_without_doc_id_ignored():
    case = base_case()
    case["companies"].append({"company_id": "Y", "name_ru": "Y", "synthetic": True})
    case["documents"][0]["company_id"] = "Y"
    reasons, _ = _null_reason(case)
    assert reasons == ["no_document"]


def test_doc_id_missing_document():
    case = base_case()
    case["claims"][0]["required_evidence"][0]["doc_id"] = "X-D404"
    reasons, _ = _null_reason(case)
    assert reasons == ["no_document"]


def test_defective_document_never_decides():
    case = with_value("0.05")                  # иначе дало бы contradicted
    case["documents"][0]["date"] = "2026-10-15"
    reasons, out = _null_reason(case)
    assert reasons == ["document_defective"]
    assert out["documents"][0]["defects"] == ["dated_before_period_end"]
    assert any("исправленный или полный документ X-D1" == m["what_ru"] for m in out["missing"])


def test_geography_mismatch_document():
    case = base_case()
    case["documents"][0]["geography"] = {"level": "company", "name": "Другая компания"}
    reasons, out = _null_reason(case)
    assert reasons == ["geography_mismatch"]
    assert "документ относится к" in out["checks"][0]["reason_ru"]


def test_contract_terms_only_for_supply_fact():
    """§C.12.2 п.2: договор против факта поставки -> null, contract_terms_only."""
    case = base_case()
    case["documents"] = [doc("X-K1", kind="supply_contract", date="2025-01-12", period=("2025-10", "2026-10"),
                             fields={"supply_change.flour": val("-0.3", "ratio")})]
    case["claims"][0] = claim("X-C1", ctype="supply_volume", value="-0.3", tol="0.05",
                              reqs=[{"rule": "value_match", "inputs": ["supply_change.flour"],
                                     "doc_kinds": ["supply_contract", "delivery_log"]}])
    reasons, out = _null_reason(case)
    assert reasons == ["contract_terms_only"]
    assert out["checks"][0]["reason_ru"] == "договор подтверждает условия, а не факт поставки"


def test_partially_supported_two_requirements_one_without_document():
    case = with_value("0.125")
    case["claims"][0]["required_evidence"].append(
        {"rule": "value_match", "inputs": ["cost_change.flour"], "doc_kinds": ["cost_breakdown"], "doc_id": "X-D9"})
    out = run(case)
    assert out["status"] == "partially_supported"
    assert out["missing"]


def test_repeat_run_byte_identical():
    a = ev.dumps(ev.check_claim(with_value("0.125"), "X-C1"))
    b = ev.dumps(ev.check_claim(with_value("0.125"), "X-C1"))
    assert a == b and '"case_sha256"' in a
