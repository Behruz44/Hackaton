"""Тесты объявленной модели: значения, выведенные вручную, и условие первого порядка численно."""
from __future__ import annotations

import itertools
import random

import pytest

from mc_contracts.validate import validate
from mc_model import declared as d
from mc_model.scenario import build_input, example


def test_hand_derived_points():
    lin = d.equilibrium("fam_linear_conduct", {"a": 100.0, "b": 1.0, "c": 30.0, "theta": 0.5})
    assert lin["retail_price"] == pytest.approx(160 / 3)          # (100*0.5 + 30) / 1.5
    assert lin["sales_volume"] == pytest.approx(140 / 3)          # 70 / 1.5
    assert lin["margin_share"] == pytest.approx(0.4375)           # (160/3 - 30) / (160/3)
    ces = d.equilibrium("fam_ces", {"A": 1000.0, "eps": 2.0, "c": 30.0, "theta": 0.5})
    assert ces["retail_price"] == pytest.approx(40.0)             # 30 * 2 / 1.5
    assert ces["sales_volume"] == pytest.approx(0.625)            # 1000 / 40**2
    assert ces["margin_share"] == pytest.approx(0.25)             # theta / eps


def _inverse_demand(family, p, q):
    if family == "fam_linear_conduct":
        return p["a"] - p["b"] * q
    return (q / p["A"]) ** (-1.0 / p["eps"])


@pytest.mark.parametrize("family", d.FAMILIES)
def test_first_order_condition_holds_numerically(family):
    rng = random.Random(7)
    for _ in range(200):
        p = {k: rng.uniform(*r) for k, r in d.RANGES[family].items()}
        p["theta"] = rng.uniform(0.0, 1.0)
        e = d.equilibrium(family, p)
        q, h = e["sales_volume"], e["sales_volume"] * 1e-6
        slope = (_inverse_demand(family, p, q + h) - _inverse_demand(family, p, q - h)) / (2 * h)
        assert _inverse_demand(family, p, q) == pytest.approx(e["retail_price"], rel=1e-9)
        assert e["retail_price"] + p["theta"] * q * slope == pytest.approx(p["c"], rel=1e-6)


def test_valid_agrees_with_equilibrium_on_all_corners_and_every_hypothesis_has_a_valid_world():
    """valid() истинна ровно там, где равновесие существует в обоих периодах; у каждой гипотезы есть мир в области."""
    for family in d.FAMILIES:
        names = list(d.RANGES[family])
        for hyp, shocks in d.HYPOTHESES.items():
            some_valid = False
            for corner in itertools.product(*(d.RANGES[family][n] for n in names)):
                p0 = dict(zip(names, corner))
                for mags in itertools.product(*(d.SHOCK_RANGES[s] for s in shocks)):
                    world = dict(zip(shocks, mags))
                    if d.valid(family, p0, world):
                        some_valid = True
                        d.observables(family, p0, world)            # не должно бросать исключений
                    else:
                        with pytest.raises(ValueError):
                            d.observables(family, p0, world)
            # снижение theta на углах области допустимо не везде: проверяем внутреннюю точку
            mid = {n: (lo + hi) / 2 for n, (lo, hi) in d.RANGES[family].items()}
            mid["theta"] = 0.5
            assert some_valid or d.valid(family, mid, {s: d.SHOCK_RANGES[s][0] for s in shocks}), (family, hyp)


def test_signed_shocks_match_hand_derived_points():
    """Точка a=100, b=1, c=30, theta=0.2: P0 = 50/1.2, Q0 = 70/1.2. Значения t1 выведены вручную из формул."""
    p0 = {"a": 100.0, "b": 1.0, "c": 30.0, "theta": 0.2}
    down = d.observables("fam_linear_conduct", p0, {"cost_down": 0.2})          # c1 = 24
    assert down["retail_price"] == pytest.approx((50 / 1.2, 44 / 1.2))
    assert down["sales_volume"] == pytest.approx((70 / 1.2, 76 / 1.2))
    assert down["margin_share"][1] == pytest.approx((44 / 1.2 - 24) / (44 / 1.2))
    softer = d.observables("fam_linear_conduct", p0, {"conduct_down": 0.1})     # theta1 = 0.1
    assert softer["retail_price"][1] == pytest.approx(40 / 1.1)
    assert softer["sales_volume"][1] == pytest.approx(70 / 1.1)
    mixed = d.observables("fam_linear_conduct", p0, {"demand_down": 0.3, "cost_up": 0.4})   # a1 = 70, c1 = 42
    assert mixed["retail_price"][1] == pytest.approx((14 + 42) / 1.2)
    assert mixed["sales_volume"][1] == pytest.approx(28 / 1.2)
    ces0 = {"A": 1000.0, "eps": 2.0, "c": 30.0, "theta": 0.5}
    ces = d.observables("fam_ces", ces0, {"conduct_down": 0.5, "cost_down": 0.1})  # theta1 = 0, c1 = 27: P1 = c1
    assert ces["retail_price"] == pytest.approx((30 * 2 / 1.5, 27.0))
    assert ces["margin_share"] == pytest.approx((0.25, 0.0))


def test_worlds_outside_the_domain_are_not_valid():
    p0 = {"a": 100.0, "b": 1.0, "c": 30.0, "theta": 0.2}
    assert not d.valid("fam_linear_conduct", p0, {"conduct_down": 0.3})          # theta1 < 0
    assert not d.valid("fam_linear_conduct", {"a": 80.0, "b": 1.0, "c": 50.0, "theta": 0.2},
                       {"demand_down": 0.4, "cost_up": 0.4})                       # a1 = 48 <= c1 = 70: рынок исчезает
    with pytest.raises(ValueError):
        d.apply_shocks("fam_linear_conduct", p0, {"cost_up": 0.1, "cost_down": 0.1})
    with pytest.raises(ValueError):
        d.apply_shocks("fam_linear_conduct", p0, {"cost_up": -0.1})
    with pytest.raises(ValueError):
        d.apply_shocks("fam_linear_conduct", p0, {"cost": 0.1})


def test_question_partitions_all_hypotheses():
    listed = [h for a in d.QUESTION["answers"] for h in a["hypothesis_ids"]]
    assert sorted(listed) == sorted(d.HYPOTHESES)
    assert d.true_answer({"conduct_up": 0.2, "cost_up": 0.1}) == "conduct_changed"
    assert d.true_answer({"conduct_down": 0.2}) == "conduct_changed"
    assert d.true_answer({"cost_down": 0.1, "demand_up": 0.2}) == "conduct_unchanged"


def test_null_hypothesis_is_declared_and_means_no_change():
    """Мир без шоков входит в модель: нулевая гипотеза есть, ответ — поведение не менялось, все переменные неподвижны."""
    assert d.HYPOTHESES["hyp_none"] == ()
    unchanged = next(a for a in d.QUESTION["answers"] if a["label"] == "conduct_unchanged")
    assert "hyp_none" in unchanged["hypothesis_ids"]
    assert d.true_answer({}) == "conduct_unchanged"
    for family in d.FAMILIES:
        p0 = {n: (lo + hi) / 2 for n, (lo, hi) in d.RANGES[family].items()}
        assert all(v0 == v1 for v0, v1 in d.observables(family, p0, {}).values())
    assert len(d.HYPOTHESES) == 3 ** len(d.FACTORS) == 27
    assert all(len({s.rsplit("_", 1)[0] for s in shocks}) == len(shocks) for shocks in d.HYPOTHESES.values())
    assert len(set(d.HYPOTHESES.values())) == 27


def test_example_scenario_input_passes_validator():
    assert [str(i) for i in validate(example())] == []


def test_gated_measurement_carries_no_observations():
    doc = build_input("probe", {m["variable"]: (1.0, 2.0) for m in d.MEASUREMENTS},
                      {"msr_retail_price": "available_public", "msr_upstream_cost": "requires_request",
                       "msr_sales_volume": "unavailable", "msr_margin_share": "requires_audit"})
    variables = {r["variable"] for r in doc["records"] if r["type"] == "observation"}
    assert variables == {"retail_price"}
    assert validate(doc) == []
