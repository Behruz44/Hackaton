"""EV: doc_integrity — каждый код дефекта §C.4.1, §C.11.1 п.5, договоры §C.12.2."""
from __future__ import annotations

from decimal import Decimal

import pytest

from mc_mvp import evidence as ev
from mc_mvp.tests.test_evidence_fixtures import block, doc, series, val

CHECK = "2026-11-25"


def integ(d):
    return ev.doc_integrity(d, CHECK)


def test_clean_document_ok():
    out = integ(doc("D", fields={"cost_change.flour": val("0.125", "ratio")}))
    assert out == {"integrity": "ok", "defects": [], "defect_details": [], "sum_check": "not_applicable"}


@pytest.mark.parametrize("d,code", [
    (doc("D", period=("2026-10", "2025-10")), "bad_period"),
    (doc("D", date="2026-10-31"), "dated_before_period_end"),
    (doc("D", date="2026-11-26"), "dated_after_check"),
    (doc("D", integrity=[block("b", "100", None)]), "incomplete"),
    (doc("D", integrity=[block("b", None, ["100"])]), "incomplete"),
    (doc("D", integrity=[block("b", "100", [])]), "incomplete"),
    (doc("D", integrity=[block("b", "100", ["60", None])]), "incomplete"),
    (doc("D", integrity=[block("b", "100", ["60", "41"])]), "sum_mismatch"),
    (doc("D", fields={"cost_share.flour": val("0.5", "ratio")}), "unit_mismatch"),
    (doc("D", fields={"cost_change.flour": val("0.5", "share")}), "unit_mismatch"),
    (doc("D", kind="invoice_series", series=series([("2025-10", "1", "10")], qty_unit="")), "unit_mismatch"),
    (doc("D", kind="invoice_series", series=series([("2025-10", "1", "10")], price_unit=None)), "unit_mismatch"),
    (doc("D", kind="delivery_log", series=series([("2025-10", "1")], price_unit="UZS/kg")), "unit_mismatch"),
    (doc("D", kind="delivery_log", series=series([("2025-09", "1")], price_unit=None)), "date_out_of_period"),
    (doc("D", integrity=[{"block_id": "b", "declared_total": val("10", "UZS"),
                          "lines": [{"label_ru": "x", "value": Decimal(10), "unit": "UZS", "date": "2026-11-01"}]}]),
     "date_out_of_period"),
    (doc("D", kind="invoice_series", series=series([("2025-10", "1", "10", "A"), ("2025-10", "2", "11", "A")])),
     "duplicate_row"),
    (doc("D", fields={"cost_change.flour": val(None, "ratio")}), "null_value"),
    (doc("D", kind="delivery_log", series=series([("2025-10", None)], price_unit=None)), "null_value"),
    (doc("D", kind="invoice_series", series=series([("2025-10", "1", None)])), "null_value"),
    (doc("D", fields={"cost_share.flour": val("1.2", "share")}), "share_out_of_range"),
    (doc("D", fields={"cost_share.flour": val("-0.1", "share")}), "share_out_of_range"),
    (doc("D", fields={"cost_share.a": val("0.6", "share"), "cost_share.b": val("0.4000000001", "share")}),
     "share_sum_exceeds_one"),
    (doc("D", fields={"supply_change.flour": val("-1.01", "ratio")}), "change_below_minus_one"),
    (doc("D", kind="delivery_log", series=series([("2025-10", "-1")], price_unit=None)), "negative_quantity"),
    (doc("D", kind="invoice_series", series=series([("2025-10", "1", "0")])), "nonpositive_price"),
    (doc("D", fields={"unit_cost_at_period_start": val("5000", "UZS/kg"),
                      "unit_price_at_period_start": val("0", "UZS/kg")}), "nonpositive_price"),
    (doc("D", fields={"unit_cost_at_period_start": val("6000", "UZS/kg"),
                      "unit_price_at_period_start": val("5800", "UZS/kg")}), "cost_share_out_of_range"),
    (doc("D", fields={"unit_cost_at_period_start": val("0", "UZS/kg"),
                      "unit_price_at_period_start": val("5800", "UZS/kg")}), "cost_share_out_of_range"),
    (doc("D", fields={"unit_cost_at_period_start": val("5000", "UZS/kg"),
                      "unit_price_at_period_start": val("5800", "UZS/t")}), "unit_mismatch"),
    (doc("D", kind="price_notice", period=None, price_before=Decimal(0), price_after=Decimal(10),
         price_unit="UZS/kg", effective_date="2026-10-01"), "nonpositive_price"),
], ids=lambda x: x if isinstance(x, str) else "")
def test_each_defect(d, code):
    out = integ(d)
    assert code in out["defects"], out
    assert out["integrity"] == "defective"


def test_all_defects_collected_in_table_order():
    d = doc("D", date="2026-12-01", period=("2026-10", "2025-10"),
            fields={"cost_share.flour": val("1.5", "share"), "cost_change.flour": val("-2", "ratio")})
    out = integ(d)
    assert out["defects"] == ["bad_period", "dated_after_check", "share_out_of_range",
                              "share_sum_exceeds_one", "change_below_minus_one"]
    assert [x["code"] for x in out["defect_details"]] == out["defects"]


def test_sum_tolerance_relative_inclusive():
    assert integ(doc("D", integrity=[block("b", "1000", ["600", "405"])]))["sum_check"] == "ok"        # ровно 0,5%
    assert integ(doc("D", integrity=[block("b", "1000", ["600", "405.0001"])]))["sum_check"] == "mismatch"
    assert integ(doc("D", integrity=[block("b", "0", ["0", "0"])]))["sum_check"] == "ok"
    assert integ(doc("D", integrity=[block("b", "0", ["0", "0.001"])]))["sum_check"] == "mismatch"


def test_both_null_sum_not_checked():
    out = integ(doc("D", integrity=[block("b", None, None)]))
    assert out["integrity"] == "ok" and out["sum_check"] == "not_applicable"


def test_two_blocks_ok():
    out = integ(doc("D", integrity=[block("start", "5000", ["3240", "600", "700", "260", "200"]),
                                    block("end", "5580", ["3645", "720", "742", "273", "200"])]))
    assert out["integrity"] == "ok" and out["sum_check"] == "ok"


def test_share_sum_exactly_one_ok():
    d = doc("D", fields={"cost_share.flour": val("0.648", "share"), "cost_share.energy": val("0.12", "share"),
                         "cost_share.labor": val("0.14", "share"), "cost_share.packaging": val("0.052", "share"),
                         "cost_share.rent": val("0.04", "share")})
    assert integ(d)["integrity"] == "ok"


def test_contract_validity_after_signing_not_defect():
    """§C.12.2 п.1: договор подписан до начала периода действия — не дефект."""
    d = doc("C", kind="supply_contract", date="2025-01-12", period=("2025-01", "2026-12"))
    assert integ(d)["integrity"] == "ok"
    late = doc("C", kind="supply_contract", date="2026-11-26", period=("2025-01", "2026-12"))
    assert integ(late)["defects"] == ["dated_after_check"]


def test_invoice_qty_null_is_not_defect():
    """qty = null в invoice_series — не дефект, а quantity_missing в правиле (§C.4.4)."""
    out = integ(doc("D", kind="invoice_series", series=series([("2025-10", None, "10"), ("2026-10", "1", "11")])))
    assert out["integrity"] == "ok"


def test_cost_share_one_allowed_range():
    d = doc("D", fields={"unit_cost_at_period_start": val("5800", "UZS/kg"),
                         "unit_price_at_period_start": val("5800", "UZS/kg")})
    assert integ(d)["integrity"] == "ok"
