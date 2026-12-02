"""Бенчмарк скрининга: статистика против значений, выведенных вручную или из таблиц, и воспроизводимость миров."""
from __future__ import annotations

import math

import pytest

from mc_devsim.screening import baselines, stats, worlds


def test_t_distribution_against_known_values():
    # табличные значения: P(T_10 > 2.228) = 0.025; P(T_1 > 1) = 0.25 (Коши); P(T_df > 0) = 0.5
    assert stats.t_sf(2.228, 10) == pytest.approx(0.025, abs=1e-4)
    assert stats.t_sf(1.0, 1) == pytest.approx(0.25, abs=1e-12)
    assert stats.t_sf(0.0, 7) == pytest.approx(0.5, abs=1e-12)
    assert stats.t_sf(-1.0, 1) == pytest.approx(0.75, abs=1e-12)


def test_holm_by_hand():
    # p = 0.01, 0.04, 0.03, m = 3: по возрастанию 0.01·3 = 0.03; 0.03·2 = 0.06; max(0.06, 0.04·1) = 0.06
    assert stats.holm({"a": 0.01, "b": 0.04, "c": 0.03}) == pytest.approx({"a": 0.03, "b": 0.06, "c": 0.06})


def test_ols_exact_fit():
    x = [[1.0, t, t * t] for t in range(8)]
    y = [2 + 3 * t - 0.5 * t * t for t in range(8)]
    f = stats.ols(x, y)
    assert f["beta"] == pytest.approx([2, 3, -0.5], abs=1e-9)


def test_b2_recovers_exact_asymmetry():
    """Без шума: dp_t = 0.8·max(dc_t, 0) + 0.3·min(dc_t, 0) → A = 0.5 точно, p ≈ 0 (вычет шума ~ 0)."""
    import random
    rng = random.Random(1)
    dc = [rng.gauss(0, 0.04) for _ in range(70)]
    lc, lp = [0.0], [0.0]
    for t in range(1, 70):
        lc.append(lc[-1] + dc[t])
        lp.append(lp[-1] + 0.8 * max(dc[t], 0) + 0.3 * min(dc[t], 0) + rng.gauss(0, 1e-6))
    pair = {"pair_id": "p", "months": worlds.months(70), "input_price": [math.exp(v) for v in lc],
            "output_price": [math.exp(v) for v in lp]}
    r = baselines.b2_pair(pair)
    assert r["asymmetry"] == pytest.approx(0.5, abs=1e-3) and r["p_value"] < 1e-6


def test_insufficient_when_few_down_months():
    n = 70
    pair = {"pair_id": "p", "months": worlds.months(n), "input_price": [100 * 1.02 ** t for t in range(n)],
            "output_price": [200 * 1.01 ** t for t in range(n)]}
    assert baselines.b2_pair(pair)["status"] == "insufficient_data"
    assert baselines.b1_pair(pair)["status"] == "insufficient_data"


def test_gap_breaks_differences():
    assert baselines.diffs([1.0, None, 2.0, 4.0])[1:] == [None, None, pytest.approx(math.log(2))]


def test_worlds_reproducible_and_schema():
    a, ta = worlds.family(5, "null_missing", 3)
    b, tb = worlds.family(5, "null_missing", 3)
    assert a == b and ta == tb
    assert a["schema"] == "mc_screen.input/0.1" and a["synthetic"] is True and len(a["pairs"]) == 7
    for p in a["pairs"]:
        assert len(p["months"]) == len(p["output_price"]) == len(p["input_price"])
        assert all(v is None or v > 0 for v in p["output_price"] + p["input_price"])
    _, talt = worlds.family(5, "alt_speed", 0)
    assert all(v["effect_within_K3"] > 0 and abs(v["effect_cpt_up_minus_down"]) < 1e-9 for v in talt["pairs"].values())
    _, tnull = worlds.family(5, "null_linear", 0)
    assert all(v["effect_cpt_up_minus_down"] == 0 for v in tnull["pairs"].values())
