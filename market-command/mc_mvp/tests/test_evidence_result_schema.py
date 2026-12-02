"""EV result schema: the schema itself, its code lists against the module, and real outputs against it.

Every check_claim / check_case output in all EV test modules is also validated by the autouse fixture
validate_ev_outputs (test_evidence_fixtures.py).
"""
from __future__ import annotations

import copy
from decimal import Decimal

import pytest

from mc_mvp import evidence as ev
from mc_mvp.tests.test_evidence_fixtures import (
    JSON,
    assert_valid_result,
    base_case,
    result_errors,
    result_validator,
    validate_ev_outputs,  # noqa: F401 - autouse: outputs are schema-checked
)

CASE_PATH = ev.ROOT / "data/synthetic/ev_case_three_companies_v1/case.json"


def schema() -> JSON:
    out: JSON = result_validator().schema
    return out


def consts(name: str) -> list[str]:
    return [entry["const"] for entry in schema()["$defs"][name]["oneOf"]]


def test_schema_is_valid_2020_12() -> None:
    assert schema()["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema()["$id"] == "mc_mvp.evidence_result/0.2"


@pytest.mark.parametrize("name", ["reason_code", "status_reason", "note_code", "scope_note_code", "defect_code",
                                  "refusal_code"])
def test_every_code_names_its_contract_rule(name: str) -> None:
    entries = schema()["$defs"][name]["oneOf"]
    codes = [e["const"] for e in entries]
    assert len(codes) == len(set(codes)), "duplicate codes"
    for e in entries:
        assert e.get("x-rules"), e["const"]
        assert e.get("x-contract"), e["const"]
        if name == "reason_code":
            assert set(e["x-appears-in"]) <= {"check", "missing", "not_used_reason"}, e["const"]


def test_reason_codes_match_module() -> None:
    module_codes = ({ev.WITHIN_CLAIM, ev.OUTSIDE_CLAIM, ev.OTHER_COST_STRUCTURE, ev.NO_DECISIVE_CHECK}
                    | set(ev.NULL_REASON_UZ) | set(ev.STATUS_REASON_MISSING))
    assert set(consts("reason_code")) == module_codes
    assert set(schema()["$defs"]["null_reason"]["enum"]) == set(ev.NULL_REASON_UZ)
    assert set(schema()["$defs"]["not_used_reason"]["enum"]) <= set(ev.NULL_REASON_UZ)


def test_reason_code_usage_is_consistent() -> None:
    entries = {e["const"]: e for e in schema()["$defs"]["reason_code"]["oneOf"]}
    for code in ev.NULL_REASON_UZ:
        assert "check" in entries[code]["x-appears-in"], code
    for code in schema()["$defs"]["not_used_reason"]["enum"]:
        assert "not_used_reason" in entries[code]["x-appears-in"], code
    for code in (ev.WITHIN_CLAIM, ev.OUTSIDE_CLAIM):
        assert entries[code]["x-appears-in"] == ["check"]


def test_other_code_lists_match_module() -> None:
    assert set(consts("status_reason")) == set(ev.STATUS_REASON_MISSING)
    assert set(consts("note_code")) == set(ev.NOTES)
    assert set(consts("scope_note_code")) == set(ev.SCOPE_NOTES)
    assert consts("defect_code") == list(ev.DEFECT_ORDER)
    assert set(consts("refusal_code")) == set(ev.REFUSAL_CODES)
    assert set(schema()["$defs"]["status"]["enum"]) == set(ev.STATUSES)


def test_demo_outputs_valid_also_after_json_round_trip() -> None:
    summary = ev.check_case(CASE_PATH)
    assert summary["status"] == "checked"
    assert_valid_result(ev.parse_json(ev.dumps(summary)))
    for claim in ev.load_case(CASE_PATH)["case"]["claims"]:
        out = ev.check_claim(CASE_PATH, claim["claim_id"])
        assert_valid_result(ev.parse_json(ev.dumps(out)))


def test_refusals_valid() -> None:
    bad = base_case()
    bad["claims"][0].pop("geography")
    assert ev.check_claim(bad, "X-C1")["status"] == "refused"
    assert ev.check_claim(base_case(), "NOPE")["refusal_code"] == "unknown_claim"
    assert ev.check_case({"schema": "x"})["status"] == "refused"


def test_fixture_saw_outputs(validate_ev_outputs: list[JSON]) -> None:  # noqa: F811 - the fixture itself
    ev.check_claim(base_case(), "X-C1")
    assert len(validate_ev_outputs) == 1


# ---------- the schema rejects drift

def _demo_claim(claim_id: str) -> JSON:
    out: JSON = copy.deepcopy(ev.check_claim(CASE_PATH, claim_id))
    return out


@pytest.mark.parametrize(("claim_id", "mutate"), [
    ("B-C2", lambda r: r["checks"][0].update(reason_code="looks_fine")),
    ("B-C2", lambda r: r["checks"][0].update(reason_code=ev.OUTSIDE_CLAIM)),           # passed is true
    ("C-C1", lambda r: r["checks"][0].update(null_reason=None)),                       # passed is null
    ("B-C1", lambda r: r.update(contradictions=[])),                                   # C.6.1 invariant
    ("C-C1", lambda r: r.update(missing=[])),                                          # C.6.1 invariant
    ("B-C2", lambda r: r.update(status="violation")),
    ("B-C2", lambda r: r.update(extra_field=1)),
    ("B-C2", lambda r: r["documents"][0].update(defects=["broken"])),
    ("B-C2", lambda r: r["provenance"].update(case_sha256="abc")),
    ("B-C2", lambda r: r["checks"][0].update(f5={"status": "checked"})),               # f5 only for market_context
    ("C-C2", lambda r: r["missing"][0].update(reason_code="no_market")),
    ("A-C1", lambda r: r["notes"].append({"code": "guilty", "text_ru": "x", "text_uz": "x"})),
    ("A-C1", lambda r: r["checks"][0]["computed"].update(value="0.1")),
    ("A-C1", lambda r: r["checks"][0]["inputs"][0].update(source="llm")),
])
def test_schema_rejects_drift(claim_id: str, mutate: object) -> None:
    out = _demo_claim(claim_id)
    assert callable(mutate)
    mutate(out)
    assert result_errors(out), "mutated output must be rejected"


def test_numbers_are_decimal_in_valid_output() -> None:
    out = _demo_claim("B-C2")
    assert isinstance(out["checks"][0]["computed"]["value"], Decimal)
    assert not result_errors(out)
