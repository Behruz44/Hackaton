import math
from fractions import Fraction

import pytest

from mc_verify import calc as C


def brute_cdf(N0, M, n, k):
    """Независимая проверка гипергеометрии: прямое перечисление через рекуррентное отношение вероятностей."""
    total = Fraction(0)
    for j in range(0, k + 1):
        if j > M or n - j > N0 - M or n - j < 0:
            continue
        total += Fraction(math.comb(M, j) * math.comb(N0 - M, n - j), math.comb(N0, n))
    return total


@pytest.mark.parametrize("N0,M,n,k", [(20, 5, 7, 1), (30, 0, 10, 0), (30, 30, 10, 3), (50, 10, 0, 0), (12, 6, 12, 5)])
def test_hyper_cdf_matches_enumeration(N0, M, n, k):
    assert C.hyper_cdf_le(N0, M, n, k) == brute_cdf(N0, M, n, k)


def test_hyper_pmf_sums_to_one():
    N0, M, n = 40, 13, 17
    assert C.hyper_cdf_le(N0, M, n, n) == 1


def test_upper_bound_definition():
    a = Fraction(1, 20)
    for N0, n, k in [(9500, 300, 0), (9500, 1033, 0), (500, 60, 2), (100, 100, 3)]:
        mu = C.hypergeom_upper_bound_exact(N0, n, k, a)
        assert C.hyper_cdf_le(N0, mu, n, k) > a
        if mu < N0:
            assert C.hyper_cdf_le(N0, mu + 1, n, k) <= a


def test_min_n_definition():
    a = Fraction(1, 20)
    for N0, ms, k in [(9500, 25, 0), (2000, 40, 1), (300, 10, 0)]:
        n = C.min_n_support_exact(N0, ms, a, k)
        assert C.hyper_cdf_le(N0, ms + 1, n, k) <= a
        assert C.hyper_cdf_le(N0, ms + 1, n - 1, k) > a


def test_blindspot_numbers():
    assert C.fnr_threshold_count([100], {"tau": 0.2}) == 25
    assert C.hypergeom_upper_bound([9500, 300, 0], {"alpha": 0.05}) == 92
    assert C.hypergeom_upper_bound([9500, 1033, 0], {"alpha": 0.05}) == 25
    assert C.hypergeom_min_n_support([9500, 25], {"alpha": 0.05, "k": 0}) == 1033
    assert float(C.hypergeom_support_pvalue([9500, 300, 0, 25], {})) == pytest.approx(0.43369499347767165, rel=1e-12)
    assert float(C.hypergeom_support_pvalue([9500, 1033, 0, 25], {})) == pytest.approx(0.049927372808699716, rel=1e-12)
    assert C.hypergeom_refute_pvalue([9500, 300, 0, 25], {}) == 1


def test_refute_pvalue_positive_k():
    p = C.refute_pvalue_exact(1000, 100, 3, 10)
    assert p == 1 - C.hyper_cdf_le(1000, 10, 100, 2)
    assert 0 < p < 1


@pytest.mark.parametrize("x,d,e,mask", [
    (26.7, 2.0, 0.0, 4), (-6.67, 2.0, 0.0, 1), (0.0, 2.0, 0.0, 2), (1.3333333333333333, 2.0, 1.5, 6),
    (2.0, 2.0, 0.0, 2), (-2.0, 2.0, 0.0, 2), (0.0, 0.5, 3.0, 7), (2.5, 2.0, 0.5, 6),
])
def test_outcome_set_sign(x, d, e, mask):
    assert C.outcome_set_sign([x], {"dead_zone": d, "noise_halfwidth": e}) == mask


def test_simple_functions():
    assert C.pct_change([25000, 20000], {}) == 25.0
    assert C.jevons_index([25000, 20000, 21000, 20000], {"base": 100}) == pytest.approx(114.564392373896, rel=1e-12)
    assert C.pass_through([25000, 20000, 19000, 15000], {}) == 1.25
    assert C.difference([0.136, 0.12], {}) == pytest.approx(0.016)
    assert C.mean([1, 2, 3, 4], {}) == 2.5
    assert C.ratio([3, 4], {}) == 0.75
    with pytest.raises(C.CalcError):
        C.pct_change([1, 0], {})
    with pytest.raises(C.CalcError):
        C.compute("pct_change", [1, 2], {"unexpected": 1})


def test_clopper_pearson_property():
    for x, n in [(0, 300), (3, 50), (10, 10)]:
        u = C.clopper_pearson_upper([x, n], {"alpha": 0.05})
        if x == n:
            assert u == 1.0
            continue
        assert C._binom_cdf(x, n, u) >= 0.05
        assert C._binom_cdf(x, n, u + 1e-9) < 0.05 + 1e-6
    assert C.clopper_pearson_upper([0, 300], {"alpha": 0.05}) == pytest.approx(1 - 0.05 ** (1 / 300), rel=1e-9)


def test_values_match_rule():
    assert C.values_match(25, 25, "fnr_threshold_count")
    assert not C.values_match(26, 25, "fnr_threshold_count")
    assert C.values_match(114.564392373896, 114.56439237389606, "jevons_index")
    assert not C.values_match(114.5644, 114.56439237389606, "jevons_index")


@pytest.mark.parametrize("x,n", [(411, 500), (0, 5000), (4990, 5000), (2500, 10000), (12, 100000), (99999, 100000)])
def test_clopper_pearson_large_n(x, n):
    """Большие n (находка W5 к валидатору 0.2.1): граница — не точечная доля и удовлетворяет определению."""
    u = C.clopper_pearson_upper([x, n], {"alpha": 0.05})
    assert u > x / n
    assert C._binom_cdf(x, n, u) == pytest.approx(0.05, rel=1e-6)


def test_clopper_pearson_411_of_500():
    assert C.clopper_pearson_upper([411, 500], {"alpha": 0.05}) == pytest.approx(0.850, abs=5e-4)


def test_clopper_pearson_matches_beta_quantile_by_bisection_on_exact_cdf():
    """Независимая сверка на малом n: точный CDF в Fraction и бисекция по рациональным числам."""
    from fractions import Fraction
    import math
    x, n = 3, 40
    def cdf(p):
        return sum(Fraction(math.comb(n, j)) * p ** j * (1 - p) ** (n - j) for j in range(x + 1))
    lo, hi = Fraction(0), Fraction(1)
    for _ in range(60):
        mid = (lo + hi) / 2
        if cdf(mid) >= Fraction(1, 20):
            lo = mid
        else:
            hi = mid
    assert C.clopper_pearson_upper([x, n], {"alpha": 0.05}) == pytest.approx(float(lo), rel=1e-12)
