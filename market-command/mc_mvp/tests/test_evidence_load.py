"""EV: загрузка кейса — Decimal, схема, отказы L1–L12 без исключений (§C.3.3, §C.11.2, §C.12.3)."""
from __future__ import annotations

import ast
import json
from decimal import Decimal
from pathlib import Path

import pytest

from mc_mvp import evidence as ev
from mc_mvp.tests.test_evidence_fixtures import AUDITOR, base_case, claim, doc, series, val

EV_PATH = Path(ev.__file__)


def _write(tmp_path, obj, name="case.json", newline="\n"):
    text = ev.dumps(obj) if not isinstance(obj, str) else obj
    p = tmp_path / name
    p.write_bytes(text.replace("\n", newline).encode("utf-8"))
    return p


# ---------- Decimal, без вещественных чисел

def test_module_has_no_float():
    """§C.12.3: в модуле нет ни имени float, ни вещественных литералов."""
    tree = ast.parse(EV_PATH.read_text(encoding="utf-8"))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert "float" not in names
    floats = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, float)]
    assert floats == []


def test_numbers_loaded_as_decimal(tmp_path):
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
    assert type(m["value"]) is Decimal and m["value"] == Decimal("0.1")
    assert type(m["tolerance"]) is Decimal


def test_case_A_share_sum_exactly_one_is_not_defect(tmp_path):
    """Приёмка v0.2.1: доли с суммой ровно 1 — без дефекта. 0,2 + 0,4 + 0,3 + 0,1 во float даёт
    1,0000000000000002 (пример контракта 0,1 + 0,2 + 0,7 во float случайно даёт ровно 1,0 — не годится для теста)."""
    case = base_case()
    case["documents"][0]["fields"] = {
        "cost_share.a": val("0.2", "share"), "cost_share.b": val("0.4", "share"), "cost_share.c": val("0.3", "share"),
        "cost_share.d": val("0.1", "share"),
        "cost_change.flour": val("0.125", "ratio")}
    p = _write(tmp_path, case)
    loaded = ev.load_case(p)
    assert loaded["status"] == "loaded"
    shares = [f["value"] for k, f in loaded["case"]["documents"][0]["fields"].items() if k.startswith("cost_share.")]
    assert sum(shares) == 1
    integ = ev.doc_integrity(loaded["case"]["documents"][0], loaded["case"]["check_date"])
    assert "share_sum_exceeds_one" not in integ["defects"]
    assert integ["integrity"] == "ok"
    # тот же текст, прочитанный обычным json.loads, дал бы сумму больше 1 — модуль так не читает
    naive = json.loads(p.read_text(encoding="utf-8"))
    total = 0          # обычное сложение по порядку (sum() в Python 3.12+ компенсирует ошибку округления)
    for k in ("cost_share.a", "cost_share.b", "cost_share.c", "cost_share.d"):
        total = total + naive["documents"][0]["fields"][k]["value"]
    assert total > 1


def test_float_object_refused():
    case = base_case()
    case["claims"][0]["metric"]["value"] = 0.125   # вещественное число извне
    out = ev.load_case_data(case)
    assert out["status"] == "refused" and out["refusal_code"] == "not_decimal"
    assert "metric.value" in out["refusal_reason"]


def test_dumps_rejects_float():
    with pytest.raises(TypeError):
        ev.dumps({"x": 0.5})


# ---------- хеш и стабильность

def test_case_hash_ignores_crlf_key_order_and_number_spelling(tmp_path):
    case = base_case()
    text = ev.dumps(case).replace("{", "{\n")
    a = ev.load_case(_write(tmp_path, text, "a.json", "\n"))
    b = ev.load_case(_write(tmp_path, text, "b.json", "\r\n"))
    c = ev.load_case(_write(tmp_path, ev.dumps(case).replace("0.125", "0.1250").replace(",", ", "), "c.json"))
    assert a["status"] == b["status"] == c["status"] == "loaded"
    assert a["case_sha256"] == b["case_sha256"] == c["case_sha256"]
    assert a["file_sha256"] != b["file_sha256"]
    reordered = dict(reversed(list(case.items())))
    assert ev.sha256_canonical(reordered) == a["case_sha256"]


def test_bom_accepted(tmp_path):
    p = tmp_path / "bom.json"
    p.write_bytes(b"\xef\xbb\xbf" + ev.dumps(base_case()).encode("utf-8"))
    assert ev.load_case(p)["status"] == "loaded"


# ---------- отказы без исключений

@pytest.mark.parametrize("text,code", [
    ("{", "bad_json"),
    ('{"a": NaN}', "bad_json"),
    ('{"a": 1, "a": 2}', "bad_json"),
    ("[]", "schema"),
])
def test_bad_json_refused(tmp_path, text, code):
    out = ev.load_case(_write(tmp_path, text))
    assert out["status"] == "refused" and out["refusal_code"] == code
    assert out["refusal_reason"].startswith("кейс не принят")


def test_unreadable_path_refused(tmp_path):
    out = ev.load_case(tmp_path / "нет_такого.json")
    assert out["status"] == "refused" and out["refusal_code"] == "unreadable"
    assert ev.load_case(None)["status"] == "refused"


def test_not_utf8_refused(tmp_path):
    p = tmp_path / "cp.json"
    p.write_bytes('{"a": "ц"}'.encode("cp1251"))
    assert ev.load_case(p)["refusal_code"] == "encoding"


def _refused(case):
    out = ev.load_case_data(case)
    assert out["status"] == "refused", out
    return out


@pytest.mark.parametrize("mutate", [
    lambda c: c.pop("check_date"),
    lambda c: c["documents"][0].pop("issuer"),
    lambda c: c["documents"][0].pop("geography"),
    lambda c: c["claims"][0].pop("geography"),
    lambda c: c["documents"][0]["issuer"].update(type="partner"),
    lambda c: c["claims"][0]["geography"].update(level="district"),
    lambda c: c["documents"][0].pop("period"),
    lambda c: c["claims"][0]["metric"].update(unit="percent"),
    lambda c: c["claims"][0]["metric"].update(tolerance=Decimal("-0.1")),
    lambda c: c["claims"][0]["metric"]["period"].update(to="2026-13"),
    lambda c: c.update(check_date="25.11.2026"),
    lambda c: c["claims"][0]["metric"].update(value="0.1"),
    lambda c: c["claims"][0]["metric"].update(value=True),
], ids=["no_check_date", "no_issuer", "no_doc_geography", "no_claim_geography", "bad_issuer_type", "bad_geo_level",
        "no_period", "unit_percent", "negative_tolerance", "bad_month", "bad_date_format", "value_string", "value_bool"])
def test_schema_refusals(mutate):
    case = base_case()
    mutate(case)
    out = _refused(case)
    assert out["refusal_code"] == "schema"
    assert all(e["code"] == "schema" for e in out["errors"])


def test_scope_required_for_cost_pass_through():
    case = base_case()
    case["claims"][0] = claim("X-C1", ctype="cost_pass_through", op=">=",
                              reqs=[{"rule": "pass_through_bound", "inputs": ["cost_share.flour", "cost_change.flour"],
                                     "doc_kinds": ["cost_breakdown"]}])
    assert _refused(case)["refusal_code"] == "schema"
    case["claims"][0]["scope"] = "full"
    assert ev.load_case_data(case)["status"] == "loaded"
    case["claims"][0]["metric"]["operator"] = "="
    assert _refused(case)["refusal_code"] == "schema"


def test_calendar_date_checked():
    case = base_case()
    case["documents"][0]["date"] = "2026-02-30"
    assert _refused(case)["refusal_code"] == "bad_date"


@pytest.mark.parametrize("mutate,code", [
    (lambda c: c["documents"].append(doc("X-D1")), "L1"),
    (lambda c: c["documents"].append(doc("X-D9", company="Q")), "L2"),
    (lambda c: c["claims"][0].update(statement_id="NOPE"), "L3"),
    (lambda c: c["claims"][0]["metric"]["period"].update({"from": "2026-11"}), "L4"),
    (lambda c: c.update(synthetic=False), "L7"),
    (lambda c: c["claims"][0]["required_evidence"].append(
        {"rule": "pass_through_bound", "inputs": ["cost_share.a", "cost_change.a"], "doc_kinds": ["cost_breakdown"]}), "L8"),
    (lambda c: c["claims"][0]["required_evidence"][0].update(doc_kinds=["sales_report"]), "L8"),
    (lambda c: c["claims"][0]["required_evidence"][0].update(inputs=["sales_change.bread"]), "L9"),
    (lambda c: c["claims"][0]["required_evidence"].append(
        {"rule": "series_change", "aggregation": "sum_qty", "doc_kinds": ["invoice_series"]}), "L10"),
    (lambda c: c["statements"][0].update(date="2026-11-26"), "L11"),
    (lambda c: (c["documents"].append(doc("X-D2", kind="invoice_series", series=series([("2025-10", "1", "10")]))),
                c["claims"][0]["required_evidence"][0].update(doc_id="X-D2")), "L12"),
], ids=["L1", "L2", "L3", "L4", "L7", "L8_rule", "L8_kind", "L9", "L10", "L11", "L12"])
def test_semantic_refusals(mutate, code):
    case = base_case()
    mutate(case)
    out = _refused(case)
    assert out["refusal_code"] == code, out["errors"]


def test_L3_statement_of_other_company():
    case = base_case()
    case["companies"].append({"company_id": "Y", "name_ru": "Y", "synthetic": True})
    case["statements"].append({"statement_id": "Y-S1", "company_id": "Y", "date": "2026-11-01"})
    case["claims"][0]["statement_id"] = "Y-S1"
    assert _refused(case)["refusal_code"] == "L3"


def test_L5_unpaired_pass_through_inputs():
    case = base_case()
    case["claims"][0] = claim("X-C1", ctype="cost_pass_through", op=">=", scope="full",
                              reqs=[{"rule": "pass_through_bound", "inputs": ["cost_share.flour", "cost_change.gas"],
                                     "doc_kinds": ["cost_breakdown"]}])
    assert _refused(case)["refusal_code"] == "L5"


def test_check_claim_on_refused_case_does_not_raise():
    case = base_case()
    case["claims"][0].pop("geography")
    out = ev.check_claim(case, "X-C1")
    assert out["status"] == "refused" and out["claim_id"] == "X-C1"


def test_unknown_claim_refused():
    out = ev.check_claim(base_case(), "NOPE")
    assert out["status"] == "refused" and out["refusal_code"] == "unknown_claim"


def test_loaded_case_accepts_all_issuer_types():
    for issuer in ({"type": "self", "name": "X"}, AUDITOR, {"type": "official", "name": "Орган"},
                   {"type": "counterparty", "name": "П"}):
        case = base_case()
        case["documents"][0]["issuer"] = issuer
        assert ev.load_case_data(case)["status"] == "loaded"
