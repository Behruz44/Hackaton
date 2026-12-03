"""EV value_match (C.4.2), document selection (C.4.0), statuses and filters (C.5, C.12.1, C.12.2, C.11.2 item 5).

Assertions rely on stable codes (status, reason_code, status_reasons, note codes), not on UI text.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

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


def run(case: JSON, claim_id: str = "X-C1") -> JSON:
    out = ev.check_claim(case, claim_id)
    assert out.get("status") in ev.STATUSES, out
    return out


def with_value(x: str, op: str = "=", value: str = "0.125", tol: str = "0.005", issuer: JSON | None = None) -> JSON:
    case = base_case()
    case["documents"][0]["fields"]["cost_change.flour"] = val(x, "ratio")
    if issuer:
        case["documents"][0]["issuer"] = issuer
    case["claims"][0] = claim("X-C1", op=op, value=value, tol=tol)
    return case


@pytest.mark.parametrize(("x", "op", "value", "passed"), [
    ("0.13", "=", "0.125", True),      # boundary |x - v| = t is inclusive
    ("0.12", "=", "0.125", True),
    ("0.1300001", "=", "0.125", False),
    ("0.12", ">=", "0.125", True),     # x >= v - t
    ("0.1199", ">=", "0.125", False),
    ("0.13", "<=", "0.125", True),     # x <= v + t
    ("0.1301", "<=", "0.125", False),
])
def test_value_match_table(x: str, op: str, value: str, passed: bool) -> None:  # noqa: FBT001 - parametrized
    out = run(with_value(x, op, value))
    ch = out["checks"][0]
    assert ch["rule"] == "value_match"
    assert ch["passed"] is passed
    assert ch["null_reason"] is None
    assert ch["reason_code"] == (ev.WITHIN_CLAIM if passed else ev.OUTSIDE_CLAIM)
    assert out["status"] == ("supported" if passed else "contradicted")
    assert ch["computed"]["value"] == Decimal(x)


def test_expected_block() -> None:
    out = run(with_value("0.125", "=", "0.125"))
    assert out["checks"][0]["expected"] == {"operator": "in", "value": [Decimal("0.12"), Decimal("0.13")],
                                           "from": "claim.metric.value ± tolerance"}
    out = run(with_value("0.125", ">=", "0.125"))
    assert out["checks"][0]["expected"]["value"] == Decimal("0.12")


def test_contradicted_has_contradiction() -> None:
    out = run(with_value("0.05"))
    assert out["status"] == "contradicted"
    assert out["contradictions"] == [{"requirement_index": 0, "claim_field": "metric.value", "stated": Decimal("0.125"),
                                      "computed": Decimal("0.05"), "docs": ["X-D1"], "source": "document"}]


def test_supported_counterparty_before_statement() -> None:
    out = run(with_value("0.125"))
    assert out["status"] == "supported"
    assert out["status_reasons"] == []
    assert out["contradictions"] == []
    assert out["notes"] == []
    assert out["documents"][0]["used"] is True
    assert out["documents"][0]["issued_after_statement"] is False


def test_source_filter_self_only_true_is_insufficient() -> None:
    out = run(with_value("0.125", issuer=SELF_X))
    assert out["status"] == "insufficient_data"
    assert out["status_reasons"] == ["issuer_self_only"]
    assert "issuer_self_only" in missing_codes(out)


def test_source_filter_self_false_stays_contradicted() -> None:
    out = run(with_value("0.05", issuer=SELF_X))
    assert out["status"] == "contradicted"
    assert note_codes(out) == ["self_documents_only_contradicted"]


def test_independent_after_statement_partially_supported() -> None:
    """C.12.1 item 3: all independent documents after the statement -> at most partially_supported, flagged."""
    case = with_value("0.125", issuer=AUDITOR)
    case["statements"][0]["date"] = "2026-11-01"
    out = run(case)
    assert out["status"] == "partially_supported"
    assert out["status_reasons"] == ["independent_confirmation_after_statement"]
    assert note_codes(out) == ["issued_after_statement", "independent_confirmation_after_statement"]
    assert out["documents"][0]["issued_after_statement"] is True
    assert "independent_confirmation_after_statement" in missing_codes(out)


def test_independent_before_statement_supported_even_with_later_self_doc() -> None:
    case = with_value("0.125", issuer=AUDITOR)
    case["documents"].append(doc("X-D2", issuer=SELF_X, date="2026-11-20",
                                 fields={"cost_change.flour": val("0.125", "ratio")}))
    case["claims"][0]["required_evidence"][0]["doc_refs"] = ["X-D1", "X-D2"]
    out = run(case)
    assert out["status"] == "supported"
    assert [d["doc_id"] for d in out["documents"]] == ["X-D1", "X-D2"]


def test_only_post_statement_counterparty_is_partial_not_supported() -> None:
    case = with_value("0.125")
    case["statements"][0]["date"] = "2026-11-01"
    assert run(case)["status"] == "partially_supported"


def test_false_on_post_statement_doc_contradicted() -> None:
    case = with_value("0.05", issuer=AUDITOR)
    case["statements"][0]["date"] = "2026-11-01"
    assert run(case)["status"] == "contradicted"


def test_true_and_false_documents_inconsistent() -> None:
    case = with_value("0.125")
    case["documents"].append(doc("X-D2", fields={"cost_change.flour": val("0.2", "ratio")}))
    case["claims"][0]["required_evidence"][0]["doc_refs"] = ["X-D1", "X-D2"]
    out = run(case)
    assert out["status"] == "contradicted"
    assert out["inconsistent_documents"] == [{"requirement_index": 0, "docs_true": ["X-D1"], "docs_false": ["X-D2"]}]


# ---------- undecided checks (null) -> insufficient_data

def _insufficient(case: JSON) -> JSON:
    out = run(case)
    assert out["status"] == "insufficient_data"
    assert out["missing"], "insufficient_data => missing is not empty"
    assert out["contradictions"] == []
    assert all(ch["reason_code"] == ch["null_reason"] for ch in out["checks"])
    return out


def other_kind(doc_id: str = "X-D2") -> JSON:
    """An existing document of a kind outside doc_kinds (cost_breakdown) of the base claim."""
    return doc(doc_id, kind="sales_report", series=series([("2025-10", "1")], price_unit=None))


def test_no_document() -> None:
    case = base_case()
    case["documents"] = [other_kind()]
    case["claims"][0]["required_evidence"][0]["doc_refs"] = ["X-D2"]
    out = _insufficient(case)
    assert reason_codes(out) == ["no_document"]
    assert out["checks"][0]["doc"] is None
    assert [(d["doc_id"], d["used"], d["not_used_reason"]) for d in out["documents"]] == [
        ("X-D2", False, "no_document")]
    assert missing_codes(out) == ["no_document"]


def test_missing_field() -> None:
    case = base_case()
    case["documents"][0]["fields"] = {"cost_change.gas": val("0.2", "ratio")}
    out = _insufficient(case)
    assert reason_codes(out) == ["missing_field"]
    assert out["documents"][0]["used"] is False
    assert out["documents"][0]["not_used_reason"] == "missing_field"


def test_period_mismatch() -> None:
    case = base_case()
    case["documents"][0]["period"] = {"from": "2025-11", "to": "2026-10"}
    assert reason_codes(_insufficient(case)) == ["period_mismatch"]


def test_wrong_company_by_doc_id() -> None:
    case = base_case()
    case["companies"].append({"company_id": "Y", "name_ru": "Y", "synthetic": True})
    case["documents"].append(doc("Y-D1", company="Y", fields={"cost_change.flour": val("0.125", "ratio")}))
    case["claims"][0]["required_evidence"][0]["doc_refs"] = ["Y-D1"]
    assert reason_codes(_insufficient(case)) == ["wrong_company"]


def test_unlinked_requirement_is_no_linked_document() -> None:
    """v0.2.2: a document of the right kind exists, but without doc_refs it is not used (links are not guessed)."""
    case = base_case()
    case["claims"][0]["required_evidence"][0].pop("doc_refs")
    out = _insufficient(case)
    assert reason_codes(out) == ["no_linked_document"]
    assert out["documents"] == []
    assert missing_codes(out) == ["no_linked_document"]


def test_single_doc_id_is_a_link() -> None:
    case = base_case()
    req = case["claims"][0]["required_evidence"][0]
    req.pop("doc_refs")
    req["doc_id"] = "X-D1"
    assert run(case)["status"] == "supported"


def test_link_to_absent_document_is_refused_at_load() -> None:
    """Director 02.12 item 1: a link to a doc_id absent from the case is a structural error (L12)."""
    case = base_case()
    case["claims"][0]["required_evidence"][0]["doc_refs"] = ["X-D404"]
    out = ev.check_claim(case, "X-C1")
    assert out["status"] == "refused"
    assert out["refusal_code"] == "L12"
    assert [e["path"] for e in out["errors"]] == ["$.claims[0].required_evidence[0].doc_refs"]


def test_defective_document_never_decides() -> None:
    case = with_value("0.05")                  # would be contradicted if the document were sound
    case["documents"][0]["date"] = "2026-10-15"
    out = _insufficient(case)
    assert reason_codes(out) == ["document_defective"]
    assert out["documents"][0]["defects"] == ["dated_before_period_end"]
    assert missing_codes(out) == ["document_defective"]


def test_geography_mismatch_document() -> None:
    case = base_case()
    case["documents"][0]["geography"] = {"level": "company", "name": "Other company"}
    out = _insufficient(case)
    assert reason_codes(out) == ["geography_mismatch"]
    assert out["documents"][0]["not_used_reason"] == "geography_mismatch"


def test_contract_terms_only_for_supply_fact() -> None:
    """C.12.2 item 2: a contract against a delivery fact -> null, contract_terms_only."""
    case = base_case()
    case["documents"] = [doc("X-K1", kind="supply_contract", date="2025-01-12", period=("2025-10", "2026-10"),
                             fields={"supply_change.flour": val("-0.3", "ratio")})]
    case["claims"][0] = claim("X-C1", ctype="supply_volume", value="-0.3", tol="0.05",
                              reqs=[{"rule": "value_match", "inputs": ["supply_change.flour"],
                                     "doc_kinds": ["supply_contract", "delivery_log"], "doc_refs": ["X-K1"]}])
    out = _insufficient(case)
    assert reason_codes(out) == ["contract_terms_only"]
    assert missing_codes(out) == ["contract_terms_only"]


def test_partially_supported_two_requirements_one_without_document() -> None:
    case = with_value("0.125")
    case["documents"].append(other_kind("X-D9"))
    case["claims"][0]["required_evidence"].append(
        {"rule": "value_match", "inputs": ["cost_change.flour"], "doc_kinds": ["cost_breakdown"], "doc_id": "X-D9"})
    out = run(case)
    assert out["status"] == "partially_supported"
    assert reason_codes(out) == [ev.WITHIN_CLAIM, "no_document"]
    assert missing_codes(out) == ["no_document"]


def test_repeat_run_byte_identical() -> None:
    a = ev.dumps(ev.check_claim(with_value("0.125"), "X-C1"))
    b = ev.dumps(ev.check_claim(with_value("0.125"), "X-C1"))
    assert a == b
    assert '"case_sha256"' in a


# ---------- no_linked_document vs no_document (Director, 2026-12-02)

def test_no_links_is_no_linked_document_not_no_document() -> None:
    """No links on the requirement: no_linked_document, even though a document of the right kind exists."""
    case = base_case()
    case["claims"][0]["required_evidence"][0].pop("doc_refs")
    out = _insufficient(case)
    assert reason_codes(out) == ["no_linked_document"]


def test_links_without_document_of_needed_kind_is_no_document() -> None:
    """Links exist, but no linked document is of the needed kind: no_document."""
    case = base_case()
    case["documents"] += [other_kind("X-D7"), other_kind("X-D8")]
    case["claims"][0]["required_evidence"][0]["doc_refs"] = ["X-D7", "X-D8"]
    out = _insufficient(case)
    assert reason_codes(out) == ["no_document"]
    assert missing_codes(out) == ["no_document"]


def test_link_to_document_of_other_kind_loads_and_gives_no_document() -> None:
    """Director 02.12 item 1: an existing document of another kind passes load; the rule returns no_document."""
    case = base_case()
    case["documents"].append(other_kind())
    case["claims"][0]["required_evidence"][0]["doc_refs"] = ["X-D2"]
    assert ev.load_case_data(case)["status"] == "loaded"
    out = _insufficient(case)
    assert reason_codes(out) == ["no_document"]
    assert missing_codes(out) == ["no_document"]


def test_other_kind_link_next_to_right_kind_is_not_used() -> None:
    """A right-kind link decides the check; the other-kind link is listed as not used (no_document)."""
    case = base_case()
    case["documents"].append(other_kind())
    case["claims"][0]["required_evidence"][0]["doc_refs"] = ["X-D1", "X-D2"]
    out = run(case)
    assert out["status"] == "supported"
    assert {d["doc_id"]: (d["used"], d["not_used_reason"]) for d in out["documents"]} == {
        "X-D1": (True, None), "X-D2": (False, "no_document")}


def test_requirement_without_link_next_to_a_linked_one_is_no_document() -> None:
    """Director 03.12 item 2 (T16): the claim links a document for one requirement; another requirement has no link of
    its own -> no_document (rule level), not no_linked_document (claim level). C.5 step 3: ok=1, nodoc=1, n=2 ->
    partially_supported."""
    case = base_case()
    case["claims"][0]["required_evidence"].append(
        {"rule": "value_match", "inputs": ["cost_change.flour"], "doc_kinds": ["cost_breakdown"]})
    out = run(case)
    assert reason_codes(out) == [ev.WITHIN_CLAIM, "no_document"]
    assert out["status"] == "partially_supported"
    assert missing_codes(out) == ["no_document"]


def test_claim_without_any_link_stays_no_linked_document() -> None:
    """The claim-level code stays when no requirement of the claim links a document."""
    case = base_case()
    case["claims"][0]["required_evidence"][0].pop("doc_refs")
    case["claims"][0]["required_evidence"].append(
        {"rule": "value_match", "inputs": ["cost_change.flour"], "doc_kinds": ["cost_breakdown"]})
    out = _insufficient(case)
    assert reason_codes(out) == ["no_linked_document", "no_linked_document"]
