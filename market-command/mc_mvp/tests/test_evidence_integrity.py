"""EV doc_integrity: every defect code of C.4.1, C.11.1 item 5, contracts per C.12.2."""
from __future__ import annotations

from decimal import Decimal

import pytest

from mc_mvp import evidence as ev
from mc_mvp.tests.test_evidence_fixtures import (
    JSON,
    base_case,
    block,
    doc,
    series,
    val,
    validate_ev_outputs,  # noqa: F401 - autouse: outputs are schema-checked
)

CHECK = "2026-11-25"


def integ(d: JSON) -> JSON:
    return ev.doc_integrity(d, CHECK)


def test_clean_document_ok() -> None:
    out = integ(doc("D", fields={"cost_change.flour": val("0.125", "ratio")}))
    assert out == {"integrity": "ok", "defects": [], "defect_details": [], "sum_check": "not_applicable"}


def _cost(cost: str, price: str, price_unit: str = "UZS/kg") -> JSON:
    return {"unit_cost_at_period_start": val(cost, "UZS/kg"), "unit_price_at_period_start": val(price, price_unit)}


DEFECT_CASES: list[tuple[str, JSON, str]] = [
    ("bad_period", doc("D", period=("2026-10", "2025-10")), "bad_period"),
    ("dated_before_period_end", doc("D", date="2026-10-31"), "dated_before_period_end"),
    ("dated_after_check", doc("D", date="2026-11-26"), "dated_after_check"),
    ("incomplete_no_lines", doc("D", integrity=[block("b", "100", None)]), "incomplete"),
    ("incomplete_no_total", doc("D", integrity=[block("b", None, ["100"])]), "incomplete"),
    ("incomplete_empty_lines", doc("D", integrity=[block("b", "100", [])]), "incomplete"),
    ("incomplete_null_line", doc("D", integrity=[block("b", "100", ["60", None])]), "incomplete"),
    ("sum_mismatch", doc("D", integrity=[block("b", "100", ["60", "41"])]), "sum_mismatch"),
    ("unit_share", doc("D", fields={"cost_share.flour": val("0.5", "ratio")}), "unit_mismatch"),
    ("unit_change", doc("D", fields={"cost_change.flour": val("0.5", "share")}), "unit_mismatch"),
    ("unit_qty", doc("D", kind="invoice_series", series=series([("2025-10", "1", "10")], qty_unit="")),
     "unit_mismatch"),
    ("unit_price", doc("D", kind="invoice_series", series=series([("2025-10", "1", "10")], price_unit=None)),
     "unit_mismatch"),
    ("unit_price_in_log", doc("D", kind="delivery_log", series=series([("2025-10", "1")], price_unit="UZS/kg")),
     "unit_mismatch"),
    ("unit_cost_price", doc("D", fields=_cost("5000", "5800", "UZS/t")), "unit_mismatch"),
    ("row_out_of_period", doc("D", kind="delivery_log", series=series([("2025-09", "1")], price_unit=None)),
     "date_out_of_period"),
    ("line_out_of_period", doc("D", integrity=[{"block_id": "b", "declared_total": val("10", "UZS"),
                                                "lines": [{"label_ru": "x", "value": Decimal(10), "unit": "UZS",
                                                           "date": "2026-11-01"}]}]), "date_out_of_period"),
    ("duplicate_row", doc("D", kind="invoice_series",
                          series=series([("2025-10", "1", "10", "A"), ("2025-10", "2", "11", "A")])), "duplicate_row"),
    ("null_field", doc("D", fields={"cost_change.flour": val(None, "ratio")}), "null_value"),
    ("null_qty_sum", doc("D", kind="delivery_log", series=series([("2025-10", None)], price_unit=None)), "null_value"),
    ("null_price", doc("D", kind="invoice_series", series=series([("2025-10", "1", None)])), "null_value"),
    ("share_above_one", doc("D", fields={"cost_share.flour": val("1.2", "share")}), "share_out_of_range"),
    ("share_negative", doc("D", fields={"cost_share.flour": val("-0.1", "share")}), "share_out_of_range"),
    ("share_sum", doc("D", fields={"cost_share.a": val("0.6", "share"), "cost_share.b": val("0.4000000001", "share")}),
     "share_sum_exceeds_one"),
    ("change_below_minus_one", doc("D", fields={"supply_change.flour": val("-1.01", "ratio")}),
     "change_below_minus_one"),
    ("negative_quantity", doc("D", kind="delivery_log", series=series([("2025-10", "-1")], price_unit=None)),
     "negative_quantity"),
    ("zero_price_row", doc("D", kind="invoice_series", series=series([("2025-10", "1", "0")])), "nonpositive_price"),
    ("zero_unit_price", doc("D", fields=_cost("5000", "0")), "nonpositive_price"),
    ("cost_above_price", doc("D", fields=_cost("6000", "5800")), "cost_share_out_of_range"),
    ("zero_cost", doc("D", fields=_cost("0", "5800")), "cost_share_out_of_range"),
    ("notice_zero_price", doc("D", kind="price_notice", period=None, price_before=Decimal(0), price_after=Decimal(10),
                              price_unit="UZS/kg", effective_date="2026-10-01"), "nonpositive_price"),
]


@pytest.mark.parametrize(("d", "code"), [(d, code) for _, d, code in DEFECT_CASES],
                         ids=[name for name, _, _ in DEFECT_CASES])
def test_each_defect(d: JSON, code: str) -> None:
    out = integ(d)
    assert code in out["defects"], out
    assert out["integrity"] == "defective"


def test_every_defect_code_covered() -> None:
    assert {code for _, _, code in DEFECT_CASES} == set(ev.DEFECT_ORDER)


def test_all_defects_collected_in_table_order() -> None:
    d = doc("D", date="2026-12-01", period=("2026-10", "2025-10"),
            fields={"cost_share.flour": val("1.5", "share"), "cost_change.flour": val("-2", "ratio")})
    out = integ(d)
    assert out["defects"] == ["bad_period", "dated_after_check", "share_out_of_range", "share_sum_exceeds_one",
                              "change_below_minus_one"]
    assert [x["code"] for x in out["defect_details"]] == out["defects"]


def test_sum_tolerance_relative_inclusive() -> None:
    assert integ(doc("D", integrity=[block("b", "1000", ["600", "405"])]))["sum_check"] == "ok"   # exactly 0.5%
    assert integ(doc("D", integrity=[block("b", "1000", ["600", "405.0001"])]))["sum_check"] == "mismatch"
    assert integ(doc("D", integrity=[block("b", "0", ["0", "0"])]))["sum_check"] == "ok"
    assert integ(doc("D", integrity=[block("b", "0", ["0", "0.001"])]))["sum_check"] == "mismatch"


def test_both_null_sum_not_checked() -> None:
    out = integ(doc("D", integrity=[block("b", None, None)]))
    assert out["integrity"] == "ok"
    assert out["sum_check"] == "not_applicable"


def test_two_blocks_ok() -> None:
    out = integ(doc("D", integrity=[block("start", "5000", ["3240", "600", "700", "260", "200"]),
                                    block("end", "5580", ["3645", "720", "742", "273", "200"])]))
    assert out["integrity"] == "ok"
    assert out["sum_check"] == "ok"


def test_case_a_shares_exactly_one_ok() -> None:
    d = doc("D", fields={"cost_share.flour": val("0.648", "share"), "cost_share.energy": val("0.12", "share"),
                         "cost_share.labor": val("0.14", "share"), "cost_share.packaging": val("0.052", "share"),
                         "cost_share.rent": val("0.04", "share")})
    assert integ(d)["integrity"] == "ok"


def test_contract_validity_after_signing_not_defect() -> None:
    """C.12.2 item 1: a contract signed before its validity period is not defective."""
    d = doc("C", kind="supply_contract", date="2025-01-12", period=("2025-01", "2026-12"))
    assert integ(d)["integrity"] == "ok"
    late = doc("C", kind="supply_contract", date="2026-11-26", period=("2025-01", "2026-12"))
    assert integ(late)["defects"] == ["dated_after_check"]


def test_contract_valid_from_after_signing_accepted_not_defect() -> None:
    """C.12.2 item 1: valid_from/valid_to later than the signing date is accepted and is not a defect."""
    case = base_case()
    contract = doc("X-K1", kind="supply_contract", date="2025-01-12", period=("2025-01", "2026-12"),
                   valid_from="2025-02-01", valid_to="2026-12-31")
    case["documents"].append(contract)
    loaded = ev.load_case_data(case)
    assert loaded["status"] == "loaded", loaded
    assert integ(loaded["case"]["documents"][1]) == {"integrity": "ok", "defects": [], "defect_details": [],
                                                    "sum_check": "not_applicable"}


def test_contract_valid_to_before_valid_from_is_bad_period() -> None:
    d = doc("X-K1", kind="supply_contract", date="2025-01-12", period=("2025-01", "2026-12"),
            valid_from="2026-12-31", valid_to="2025-02-01")
    assert integ(d)["defects"] == ["bad_period"]


def test_invoice_qty_null_is_not_defect() -> None:
    """A null qty in invoice_series is not a defect but quantity_missing in the rule (C.4.4)."""
    out = integ(doc("D", kind="invoice_series", series=series([("2025-10", None, "10"), ("2026-10", "1", "11")])))
    assert out["integrity"] == "ok"


def test_cost_equal_to_price_is_in_range() -> None:
    assert integ(doc("D", fields=_cost("5800", "5800")))["integrity"] == "ok"
