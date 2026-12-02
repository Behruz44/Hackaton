"""W7-D10: при отказе ядра введённые специалистом числа и их изменения не пропадают; статус, вердикт и план — только из ядра."""
from __future__ import annotations

import json

import pytest

from mc_mvp import investigate as inv

D10 = ("bread_flour1", "2024-03", "2025-03")
VALUES = {"volume": [1200.0, 1100.0], "margin": [0.2, 0.3]}


def d10():
    return inv.run(*D10, ["volume", "margin"], values=VALUES)


def test_w7_d10_example_returns_entered_numbers_and_changes_with_the_refusal():
    r = d10()
    assert r["status"] == "refused" and r["refusal_kind"] == "not_expressible"
    assert r["entered"] == ["margin", "volume"]                                   # прежний формат: список ключей
    by = {e["data"]: e for e in r["entered_changes"]}
    vol, mar = by["volume"], by["margin"]
    assert (vol["start_value"], vol["end_value"], vol["unit"]) == (1200.0, 1100.0, "тонн")
    assert vol["change"]["function"] == "pct_change" and vol["change"]["unit"] == "процент"
    assert vol["change"]["value"] == pytest.approx((1100.0 / 1200.0 - 1) * 100) and round(vol["change"]["value"], 2) == -8.33
    assert vol["outcome"] == ["down"]
    assert (mar["start_value"], mar["end_value"], mar["unit"]) == (0.2, 0.3, "доля")
    assert mar["change"]["function"] == "difference" and mar["change"]["value"] == pytest.approx(0.1) and mar["outcome"] == ["up"]
    for e in r["entered_changes"]:
        assert e["note"].startswith("ядро на этом наборе ответа не даёт: ")
    assert r["entered_note"].startswith("ядро на этом наборе ответа не даёт: ") and "source_authenticity" in r["entered_note"]


def test_status_verdict_summary_plan_come_only_from_the_core():
    r = d10()
    assert r["verdict"] is None and r["summary"] is None and r["plan"] is None and r["output"] is None
    assert r["core_output_sha256"] is None and len(r["core_input_sha256"]) == 64
    assert r["refusal_reason"] and "ядро" in r["refusal_reason"]
    json.dumps(r, ensure_ascii=False, allow_nan=False)


def test_core_input_and_refusal_are_unchanged_by_the_new_field():
    a, b = d10(), d10()
    assert a == b
    stripped = {k: v for k, v in a.items() if k not in ("entered_changes", "entered_note")}
    assert stripped["status"] == "refused" and stripped["refusal_kind"] == "not_expressible"


def test_one_entered_number_is_shown_when_the_core_refuses():
    r = inv.run(*D10, ["volume"], values={"volume": VALUES["volume"]})
    if r["status"] == "refused":
        assert [e["data"] for e in r["entered_changes"]] == ["volume"]
    else:                                                                          # ядро ответило — числа в summary.changes
        assert r["entered_changes"] == [] and "msr_sales_volume" in r["summary"]["changes"]


def test_ok_result_keeps_numbers_in_the_core_summary_not_in_entered_changes():
    r = inv.run(*D10, ["cost", "volume", "margin"],
                values={"cost": [100.0, 110.0], "volume": VALUES["volume"], "margin": [0.2, 0.2]})
    assert r["status"] == "ok" and r["entered_changes"] == [] and r["entered_note"] is None
    assert r["summary"]["changes"]["msr_sales_volume"]["value"] == pytest.approx(-8.333333333333334)


def test_no_numbers_or_invalid_numbers_give_no_entered_changes():
    assert inv.run(*D10, ["volume"])["entered_changes"] == []
    bad = inv.run(*D10, ["volume"], values={"volume": [0, 5]})
    assert bad["status"] == "refused" and bad["entered_changes"] == []
    assert inv.run("no_such_pair", *D10[1:], [])["entered_changes"] == []


def test_changes_equal_the_core_changes_when_the_core_does_answer():
    r = inv.run(*D10, ["cost", "volume", "margin"],
                values={"cost": [100.0, 110.0], "volume": VALUES["volume"], "margin": [0.2, 0.2]})
    assert r["status"] == "ok"                                                     # набор W7 all_three: ядро отвечает
    refused = d10()                                                                # тот же объём, маржа другая
    core = r["summary"]["changes"]["msr_sales_volume"]
    mine = next(e for e in refused["entered_changes"] if e["measurement"] == "msr_sales_volume")
    assert mine["change"]["value"] == core["value"] and mine["outcome"] == core["labels"]
    same_margin = inv.run(*D10, ["volume", "margin"], values={"volume": VALUES["volume"], "margin": [0.2, 0.2]})
    if same_margin["status"] == "refused":
        mm = next(e for e in same_margin["entered_changes"] if e["measurement"] == "msr_margin_share")
        assert mm["change"]["value"] == r["summary"]["changes"]["msr_margin_share"]["value"] == 0.0
