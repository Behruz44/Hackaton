"""W7-D22: при отказе ядра рядом с введёнными числами — наблюдённые снимком цена товара и цена входа за окно."""
from __future__ import annotations

import json

import pytest

from mc_mvp import case_file, investigate as inv

WIN = ("bread_flour1", "2025-10", "2026-10")                  # окно 12 месяцев до 2026-10 из примера W7-D22
VALUES = {"volume": [1200.0, 1100.0], "margin": [0.2, 0.3]}


def d22():
    return inv.run(*WIN, ["volume", "margin"], values=VALUES)


def by(r):
    return {e["data"]: e for e in r["observed_changes"]}


def test_w7_d22_product_price_in_the_window_is_shown_with_the_refusal():
    r = d22()
    assert r["status"] == "refused" and r["refusal_kind"] == "not_expressible"
    price, inp = by(r)["price"], by(r)["input_price"]
    assert (price["start_value"], price["end_value"], price["unit"]) == (6282.9, 6403.2, "сум/кг")
    assert price["change"]["function"] == "pct_change" and price["change"]["unit"] == "процент"
    assert price["change"]["value"] == pytest.approx((6403.2 / 6282.9 - 1) * 100) and round(price["change"]["value"], 2) == 1.91
    assert (inp["start_value"], inp["end_value"]) == (6800.8, 7019.1) and inp["proxy"] is True and price["proxy"] is False
    assert price["start_observation"] == "obs_retail_price_t0" and price["end_observation"] == "obs_retail_price_t1"
    assert price["start_period"]["start"] == "2025-10-01" and price["end_period"]["end"] == "2026-10-31"
    assert "siat.stat.uz" in price["source"]["name"] and price["source"]["ref"]
    assert price["note"].startswith("наблюдение снимка данных; ядро на этом наборе ответа не даёт: ")


def test_observed_changes_are_computed_by_the_same_registry_function_as_the_core():
    from mc_contracts import calc
    r = d22()
    for e in r["observed_changes"]:
        fn = e["change"]["function"]
        assert e["change"]["value"] == calc.compute(fn, calc.VERSION, [e["end_value"], e["start_value"]], {})
    assert by(r)["price"]["outcome"] == ["flat", "up"] and by(r)["price"]["dead_zone"] == 1.0


def test_observed_prices_stay_from_the_snapshot_even_when_cost_is_entered():
    r = inv.run(*WIN, ["cost"], values={"cost": [7000.0, 7100.0]})
    if r["status"] == "refused":
        assert (by(r)["input_price"]["start_value"], by(r)["input_price"]["end_value"]) == (6800.8, 7019.1)
        assert r["entered_changes"][0]["start_value"] == 7000.0


def test_status_verdict_summary_plan_still_only_from_the_core():
    r = d22()
    assert r["verdict"] is None and r["summary"] is None and r["plan"] is None and r["output"] is None
    assert r["core_output_sha256"] is None and len(r["core_input_sha256"]) == 64
    json.dumps(r, ensure_ascii=False, allow_nan=False)
    assert d22() == r


def test_ok_result_has_no_observed_changes_and_core_input_hash_is_unchanged():
    ok = inv.run(*WIN, [])
    assert ok["status"] == "ok" and ok["observed_changes"] == []
    r = d22()
    stripped = {k: v for k, v in r.items() if k not in ("observed_changes",)}
    assert stripped["core_input_sha256"] == inv.run(*WIN, ["volume", "margin"], values=VALUES)["core_input_sha256"]


def test_input_errors_have_no_observed_changes():
    assert inv.run("nope", "2025-10", "2026-10", [])["observed_changes"] == []
    assert inv.run("bread_flour1", "2026-10", "2025-10", [])["observed_changes"] == []


def test_case_file_carries_the_observed_price():
    r = d22()
    html, bundle = case_file.build([{"fn": "investigate.run", "request": {"pair_id": WIN[0], "start": WIN[1], "end": WIN[2]},
                                     "result": r}])
    assert bundle["status"] != "refused"
    nums = {k["label"]: k["value"] for k in bundle["steps"][0]["key_numbers"]}
    assert nums["цена товара, начало окна (наблюдение снимка)"] == 6282.9
    assert nums["цена товара, конец окна (наблюдение снимка)"] == 6403.2
    assert round(nums["цена товара, изменение (наблюдение снимка)"], 2) == 1.91
    assert "6282.9" in html or "6282,9" in html
