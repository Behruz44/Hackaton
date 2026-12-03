"""EV loading: Decimal only, schema, refusals L1-L12 without exceptions (C.3.3, C.11.2, C.12.3)."""
from __future__ import annotations

import ast
import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from mc_mvp import evidence as ev
from mc_mvp.tests.test_evidence_fixtures import (
    AUDITOR,
    JSON,
    base_case,
    claim,
    doc,
    series,
    val,
    validate_ev_outputs,  # noqa: F401 - autouse: outputs are schema-checked
)

EV_PATH = Path(ev.__file__)


def _write(tmp_path: Path, obj: object, name: str = "case.json", newline: str = "\n") -> Path:
    text = obj if isinstance(obj, str) else ev.dumps(obj)
    p = tmp_path / name
    p.write_bytes(text.replace("\n", newline).encode("utf-8"))
    return p


# ---------- Decimal only, no binary floats

def test_module_has_no_float() -> None:
    """C.12.3: neither the name ``float`` nor float literals appear in the module."""
    tree = ast.parse(EV_PATH.read_text(encoding="utf-8"))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert "float" not in names
    floats = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, float)]
    assert floats == []


def test_numbers_loaded_as_decimal(tmp_path: Path) -> None:
    text = ('{"schema":"mc_mvp.evidence_case/0.2","case_id":"c","synthetic":true,"check_date":"2026-11-25",'
            '"companies":[{"company_id":"X","name_ru":"X","synthetic":true}],'
            '"statements":[{"statement_id":"X-S1","company_id":"X","date":"2026-11-12"}],'
            '"documents":[],"claims":[{"claim_id":"X-C1","company_id":"X","statement_id":"X-S1","type":"cost_level",'
            '"text_ru":"…","geography":{"level":"company","name":"X"},'
            '"metric":{"name":"m","unit":"ratio","period":{"from":"2025-10","to":"2026-10"},"operator":"=",'
            '"value":0.1,"tolerance":0.005},'
            '"required_evidence":[{"rule":"value_match","inputs":["cost_change.flour"],"doc_kinds":["cost_breakdown"]}]}]}')
    out = ev.load_case(_write(tmp_path, text))
    assert out["status"] == "loaded", out
    m = out["case"]["claims"][0]["metric"]
    assert type(m["value"]) is Decimal
    assert m["value"] == Decimal("0.1")
    assert type(m["tolerance"]) is Decimal


def test_case_a_share_sum_exactly_one_is_not_defect(tmp_path: Path) -> None:
    """Acceptance item of v0.2.1: shares summing to exactly 1 are not a defect.

    0.2 + 0.4 + 0.3 + 0.1 in binary floats is 1.0000000000000002. (The contract's example 0.1 + 0.2 + 0.7 happens
    to give exactly 1.0 in floats, so it cannot detect float parsing.)
    """
    case = base_case()
    case["documents"][0]["fields"] = {
        "cost_share.a": val("0.2", "share"), "cost_share.b": val("0.4", "share"), "cost_share.c": val("0.3", "share"),
        "cost_share.d": val("0.1", "share"), "cost_change.flour": val("0.125", "ratio")}
    p = _write(tmp_path, case)
    loaded = ev.load_case(p)
    assert loaded["status"] == "loaded"
    fields = loaded["case"]["documents"][0]["fields"]
    assert sum(f["value"] for k, f in fields.items() if k.startswith("cost_share.")) == 1
    integ = ev.doc_integrity(loaded["case"]["documents"][0], loaded["case"]["check_date"])
    assert "share_sum_exceeds_one" not in integ["defects"]
    assert integ["integrity"] == "ok"
    naive = json.loads(p.read_text(encoding="utf-8"))   # plain json.loads -> floats
    total = 0       # sequential addition (sum() in Python 3.12+ compensates rounding error)
    for k in ("cost_share.a", "cost_share.b", "cost_share.c", "cost_share.d"):
        total = total + naive["documents"][0]["fields"][k]["value"]
    assert total > 1


def test_float_object_refused() -> None:
    case = base_case()
    case["claims"][0]["metric"]["value"] = 0.125    # a binary float from outside
    out = ev.load_case_data(case)
    assert out["status"] == "refused"
    assert out["refusal_code"] == "not_decimal"
    assert out["errors"][0]["path"] == "$.claims[0].metric.value (float)"


def test_dumps_rejects_float() -> None:
    with pytest.raises(TypeError):
        ev.dumps({"x": 0.5})


# ---------- hashes and stability

def test_case_hash_ignores_crlf_key_order_and_number_spelling(tmp_path: Path) -> None:
    case = base_case()
    text = ev.dumps(case).replace("{", "{\n")
    a = ev.load_case(_write(tmp_path, text, "a.json", "\n"))
    b = ev.load_case(_write(tmp_path, text, "b.json", "\r\n"))
    c = ev.load_case(_write(tmp_path, ev.dumps(case).replace("0.125", "0.1250"), "c.json"))
    assert a["status"] == b["status"] == c["status"] == "loaded"
    assert a["case_sha256"] == b["case_sha256"] == c["case_sha256"]
    assert a["file_sha256"] != b["file_sha256"]
    reordered = dict(reversed(list(case.items())))
    assert ev.sha256_canonical(reordered) == a["case_sha256"]


def test_bom_accepted(tmp_path: Path) -> None:
    p = tmp_path / "bom.json"
    p.write_bytes(b"\xef\xbb\xbf" + ev.dumps(base_case()).encode("utf-8"))
    assert ev.load_case(p)["status"] == "loaded"


# ---------- refusals without exceptions

@pytest.mark.parametrize(("text", "code"), [
    ("{", "bad_json"),
    ('{"a": NaN}', "bad_json"),
    ('{"a": 1, "a": 2}', "bad_json"),
    ("[]", "schema"),
])
def test_bad_json_refused(tmp_path: Path, text: str, code: str) -> None:
    out = ev.load_case(_write(tmp_path, text))
    assert out["status"] == "refused"
    assert out["refusal_code"] == code
    assert out["errors"]


def test_unreadable_path_refused(tmp_path: Path) -> None:
    out = ev.load_case(tmp_path / "missing.json")
    assert out["status"] == "refused"
    assert out["refusal_code"] == "unreadable"
    assert ev.load_case(None)["status"] == "refused"  # type: ignore[arg-type]


def test_not_utf8_refused(tmp_path: Path) -> None:
    p = tmp_path / "cp.json"
    p.write_bytes('{"a": "ц"}'.encode("cp1251"))
    assert ev.load_case(p)["refusal_code"] == "encoding"


def _refused(case: JSON) -> JSON:
    out = ev.load_case_data(case)
    assert out["status"] == "refused", out
    return out


Mutation = Callable[[JSON], Any]

SCHEMA_MUTATIONS: dict[str, Mutation] = {
    "no_check_date": lambda c: c.pop("check_date"),
    "no_issuer": lambda c: c["documents"][0].pop("issuer"),
    "no_doc_geography": lambda c: c["documents"][0].pop("geography"),
    "no_claim_geography": lambda c: c["claims"][0].pop("geography"),
    "bad_issuer_type": lambda c: c["documents"][0]["issuer"].update(type="partner"),
    "bad_geo_level": lambda c: c["claims"][0]["geography"].update(level="district"),
    "no_period": lambda c: c["documents"][0].pop("period"),
    "unit_percent": lambda c: c["claims"][0]["metric"].update(unit="percent"),
    "negative_tolerance": lambda c: c["claims"][0]["metric"].update(tolerance=Decimal("-0.1")),
    "bad_month": lambda c: c["claims"][0]["metric"]["period"].update(to="2026-13"),
    "bad_date_format": lambda c: c.update(check_date="25.11.2026"),
    "value_string": lambda c: c["claims"][0]["metric"].update(value="0.1"),
    "value_bool": lambda c: c["claims"][0]["metric"].update(value=True),
    "unit_not_canonical": lambda c: c["documents"][0]["fields"]["cost_change.flour"].update(unit="сум/кг"),
    "unit_lowercase_currency": lambda c: c["documents"][0]["fields"]["cost_change.flour"].update(unit="uzs/kg"),
    "empty_doc_refs": lambda c: c["claims"][0]["required_evidence"][0].update(doc_refs=[]),
}


@pytest.mark.parametrize("name", sorted(SCHEMA_MUTATIONS))
def test_schema_refusals(name: str) -> None:
    case = base_case()
    SCHEMA_MUTATIONS[name](case)
    out = _refused(case)
    assert out["refusal_code"] == "schema"
    assert all(e["code"] == "schema" for e in out["errors"])


def test_scope_required_for_cost_pass_through() -> None:
    case = base_case()
    case["claims"][0] = claim("X-C1", ctype="cost_pass_through", op=">=",
                              reqs=[{"rule": "pass_through_bound", "inputs": ["cost_share.flour", "cost_change.flour"],
                                     "doc_kinds": ["cost_breakdown"]}])
    assert _refused(case)["refusal_code"] == "schema"
    case["claims"][0]["scope"] = "full"
    assert ev.load_case_data(case)["status"] == "loaded"
    case["claims"][0]["metric"]["operator"] = "="
    assert _refused(case)["refusal_code"] == "schema"


def test_calendar_date_checked() -> None:
    case = base_case()
    case["documents"][0]["date"] = "2026-02-30"
    assert _refused(case)["refusal_code"] == "bad_date"


def _l12(c: JSON) -> None:
    """Director 02.12 item 1: L12 is a link to a document absent from the case."""
    c["claims"][0]["required_evidence"][0].pop("doc_refs")
    c["claims"][0]["required_evidence"][0]["doc_id"] = "X-D404"


SEMANTIC_MUTATIONS: dict[str, tuple[Mutation, str]] = {
    "L1": (lambda c: c["documents"].append(doc("X-D1")), "L1"),
    "L2": (lambda c: c["documents"].append(doc("X-D9", company="Q")), "L2"),
    "L3": (lambda c: c["claims"][0].update(statement_id="NOPE"), "L3"),
    "L4": (lambda c: c["claims"][0]["metric"]["period"].update({"from": "2026-11"}), "L4"),
    "L7": (lambda c: c.update(synthetic=False), "L7"),
    "L8_rule": (lambda c: c["claims"][0]["required_evidence"].append(
        {"rule": "pass_through_bound", "inputs": ["cost_share.a", "cost_change.a"], "doc_kinds": ["cost_breakdown"]}),
        "L8"),
    "L8_kind": (lambda c: c["claims"][0]["required_evidence"][0].update(doc_kinds=["sales_report"]), "L8"),
    "L9": (lambda c: c["claims"][0]["required_evidence"][0].update(inputs=["sales_change.bread"]), "L9"),
    "L10": (lambda c: c["claims"][0]["required_evidence"].append(
        {"rule": "series_change", "aggregation": "sum_qty", "doc_kinds": ["invoice_series"]}), "L10"),
    "L11": (lambda c: c["statements"][0].update(date="2026-11-26"), "L11"),
    "L12": (_l12, "L12"),
    "L12_refs": (lambda c: c["claims"][0]["required_evidence"][0].update(doc_refs=["X-D1", "X-D404"]), "L12"),
}


@pytest.mark.parametrize("name", sorted(SEMANTIC_MUTATIONS))
def test_semantic_refusals(name: str) -> None:
    mutate, code = SEMANTIC_MUTATIONS[name]
    case = base_case()
    mutate(case)
    out = _refused(case)
    assert out["refusal_code"] == code, out["errors"]


def test_l3_statement_of_other_company() -> None:
    case = base_case()
    case["companies"].append({"company_id": "Y", "name_ru": "Y", "synthetic": True})
    case["statements"].append({"statement_id": "Y-S1", "company_id": "Y", "date": "2026-11-01"})
    case["claims"][0]["statement_id"] = "Y-S1"
    assert _refused(case)["refusal_code"] == "L3"


def test_l5_unpaired_pass_through_inputs() -> None:
    case = base_case()
    case["claims"][0] = claim("X-C1", ctype="cost_pass_through", op=">=", scope="full",
                              reqs=[{"rule": "pass_through_bound", "inputs": ["cost_share.flour", "cost_change.gas"],
                                     "doc_kinds": ["cost_breakdown"]}])
    assert _refused(case)["refusal_code"] == "L5"


def test_check_claim_on_refused_case_does_not_raise() -> None:
    case = base_case()
    case["claims"][0].pop("geography")
    out = ev.check_claim(case, "X-C1")
    assert out["status"] == "refused"
    assert out["claim_id"] == "X-C1"


def test_unknown_claim_refused() -> None:
    out = ev.check_claim(base_case(), "NOPE")
    assert out["status"] == "refused"
    assert out["refusal_code"] == "unknown_claim"


@pytest.mark.parametrize("issuer", [{"type": "self", "name": "X"}, AUDITOR, {"type": "official", "name": "Agency"},
                                    {"type": "counterparty", "name": "Supplier"}])
def test_all_issuer_types_accepted(issuer: JSON) -> None:
    case = base_case()
    case["documents"][0]["issuer"] = issuer
    assert ev.load_case_data(case)["status"] == "loaded"


@pytest.mark.parametrize("unit", ["share", "ratio", "UZS", "UZS/kg", "UZS/t", "UZS/l", "UZS/10pcs", "t", "kg"])
def test_canonical_units_accepted(unit: str) -> None:
    case = base_case()
    case["documents"][0]["integrity"] = [{"block_id": "b", "declared_total": val("1", unit),
                                          "lines": [{"label_ru": "x", "value": Decimal(1), "unit": unit}]}]
    assert ev.load_case_data(case)["status"] == "loaded"


def test_link_to_existing_document_of_other_kind_is_not_a_load_error() -> None:
    """Director 02.12 item 1: only structural errors refuse a case; a link to another kind loads (no_document later)."""
    case = base_case()
    case["documents"].append(doc("X-D2", kind="invoice_series", series=series([("2025-10", "1", "10")])))
    case["claims"][0]["required_evidence"][0]["doc_refs"] = ["X-D1", "X-D2"]
    assert ev.load_case_data(case)["status"] == "loaded"
