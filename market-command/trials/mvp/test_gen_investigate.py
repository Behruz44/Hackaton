"""Тесты генератора F4 (без вызова продукта): независимый вывод против записанных реальных окон W3."""
from __future__ import annotations

import json

import pytest

from . import common, gen_investigate as gi


@pytest.fixture(scope="module")
def series():
    return common.read_snapshot()


@pytest.mark.parametrize("name,start,end", [("real_bread_flour1_202110_202210", "2021-10", "2022-10"),
                                            ("real_bread_flour1_202210_202310", "2022-10", "2023-10")])
def test_expected_matches_recorded_real_windows(series, name, start, end):
    doc = json.loads((common.ROOT / "handoffs" / "w3" / f"{name}.json").read_text(encoding="utf-8"))
    v = [r for r in doc["records"] if r["type"] == "verdict"][0]
    out_v = series["Хлеб пшеничный из муки 1-го сорта"]["values"]
    in_v = series["Мука пшеничная первого сорта"]["values"]
    xp, xc = gi.pct(out_v[start], out_v[end]), gi.pct(in_v[start], in_v[end])
    ex = gi.expected_verdict(xp, xc)
    listed = sorted((v.get("what_would_suffice") or {}).get("measurement_ids") or
                    v.get("measurements_that_would_identify") or [])
    assert ex["status"] == v["status"]
    assert ex["stop"] == doc["stop_condition"]
    assert ex["M_star"] == listed


def test_outcome_set():
    assert gi.outcome_set(3.0) == ["up"] and gi.outcome_set(-3.0) == ["down"]
    assert gi.outcome_set(0.0) == ["flat"] and gi.outcome_set(1.5) == ["flat", "up"]
    assert gi.outcome_set(-2.0) == ["down", "flat"] and gi.outcome_set(2.001) == ["up"]


def test_generate_reproducible_and_valid(series):
    g = gi.generate("pilot:test", series)
    assert {k: len(v) for k, v in g.items()} == gi.SETS
    assert common.sha256_obj(g["D"][:50]) == common.sha256_obj(gi.generate("pilot:test", series, ["D"])["D"][:50])
    for c in g["D"]:
        assert common.month_index(c["start"]) < common.month_index(c["end"])
        if c["kind"] == "world":
            assert c["world"]["true_answer"] in ("conduct_changed", "conduct_unchanged")
    assert all(c.get("missing") for c in g["M"])


def test_no_determinate_from_retail_only():
    # только цена товара как прямое свидетельство: ни при одном исходе ответ не определяется (заместитель P1)
    for xp in (-5.0, -1.5, 0.0, 1.5, 5.0):
        for xc in (-5.0, 0.0, 5.0):
            assert gi.expected_verdict(xp, xc)["status"] not in ("resolved_within_limits", "model_rejected")
