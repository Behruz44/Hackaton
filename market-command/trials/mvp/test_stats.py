"""Тесты статистики испытаний: своя реализация против реестра контрактов и точных значений."""
from __future__ import annotations

import math
import random
from fractions import Fraction

import pytest

from mc_contracts import calc
from . import power, stats


@pytest.mark.parametrize("k,n", [(0, 1), (0, 300), (3, 100), (74, 1200), (411, 500), (25, 600), (999, 1000)])
def test_cp_upper_matches_registry(k, n):
    reg = calc.compute("clopper_pearson_upper", "0.2.0", [k, n], {"alpha": 0.05})
    assert math.isclose(stats.cp_upper(k, n), reg, rel_tol=1e-9, abs_tol=1e-12)


def test_cp_known_values():
    assert abs(stats.cp_upper(411, 500) - 0.850) < 1e-3        # контракты README, исправление 0.2.2
    assert abs(stats.cp_upper(0, 300) - (1 - 0.05 ** (1 / 300))) < 1e-12
    assert abs(stats.cp_lower(300, 300) - 0.05 ** (1 / 300)) < 1e-12
    assert stats.cp_upper(5, 0) == 1.0 and stats.cp_lower(0, 10) == 0.0


def test_cp_lower_upper_duality():
    for k, n in [(10, 50), (165, 300), (1, 7)]:
        lo = stats.cp_lower(k, n)
        assert abs(stats.binom_sf(k, n, lo) - 0.05) < 1e-9
        up = stats.cp_upper(k, n)
        assert abs(stats.binom_cdf(k, n, up) - 0.05) < 1e-9


def test_hypergeom_exact_small():
    # ручной расчёт: N=10, M=3, n=4: P(K=0) = C(7,4)/C(10,4) = 35/210
    assert stats.hyper_pmf(0, 10, 3, 4) == Fraction(35, 210)
    assert sum(stats.hyper_pmf(j, 10, 3, 4) for j in range(5)) == 1
    assert stats.hyper_cdf(1, 10, 3, 4) == Fraction(35 + 105, 210)


def test_blindspot_example_against_handoff():
    # handoffs/w5/detector_supported.json: T1 = 100, tau = 0.2 -> m* = 25; N0 = 9500; второй прогон n = 1255, k = 0
    assert stats.m_star(100, 0.2) == 25
    assert stats.min_n_support(9500, 25, 0.025) == 1255
    p = float(stats.support_p(9500, 1255, 0, 25))
    assert abs(p - 0.02499640512482892) < 1e-12


def test_registry_hypergeom_agrees():
    rng = random.Random(7)
    for _ in range(40):
        N0 = rng.randint(50, 3000)
        ms = rng.randint(0, 40)
        n = rng.randint(1, N0)
        k = rng.randint(0, min(n, ms + 3))
        sp = calc.compute("hypergeom_support_pvalue", "0.2.0", [N0, n, k, ms], {})
        rp = calc.compute("hypergeom_refute_pvalue", "0.2.0", [N0, n, k, ms], {})
        assert math.isclose(float(stats.support_p(N0, n, k, ms)), sp, rel_tol=1e-9, abs_tol=1e-15)
        assert math.isclose(float(stats.refute_p(N0, n, k, ms)), rp, rel_tol=1e-9, abs_tol=1e-15)


def test_power_table_matches_protocol():
    rows = {r["id"]: r for r in power.table()}
    assert rows["F3-1"]["rule"] == "PASS <=> k <= 74"
    assert rows["F3-2"]["rule"] == "PASS <=> k >= 165"
    assert rows["F6-2/F6-3"]["rule"] == "PASS <=> k <= 61"
