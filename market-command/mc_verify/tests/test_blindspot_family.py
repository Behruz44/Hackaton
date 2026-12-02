import json
from fractions import Fraction

import pytest

from mc_verify import blindspot_family as B
from mc_verify import calc as C

from .conftest import ROOT


def test_hyper_column_matches_direct_cdf():
    N0, n, J = 60, 17, 3
    for M, cdf in B.HyperColumn(N0, n, J).cdfs():
        tot = C.math.comb(N0, n)
        for j in range(J + 1):
            assert Fraction(cdf[j], tot) == C.hyper_cdf_le(N0, M, n, j)


def test_family_error_matches_brute_force_small():
    N0, m_star, runs = 80, 4, [(15, Fraction(1, 40)), (40, Fraction(1, 40))]
    got = B.family_error(N0, m_star, runs)
    best = Fraction(-1)
    sets = [B.decision_sets(N0, n, m_star, a) for n, a in runs]
    for M in range(N0 + 1):
        pw, reach = Fraction(0), Fraction(1)
        for (n, a), (ks, kr) in zip(runs, sets):
            sup = C.hyper_cdf_le(N0, M, n, ks) if ks is not None else Fraction(0)
            ref = C.hyper_sf_ge(N0, M, n, kr) if kr is not None else Fraction(0)
            pw += reach * (ref if M <= m_star else sup)
            reach *= 1 - sup - ref
        best = max(best, pw)
    assert got["max_wrong_definite"] == pytest.approx(float(best), rel=1e-15)


def test_demo_numbers_if_records_present():
    d = ROOT / "handoffs_real" / "w5"
    if not (d / "detector_supported.json").exists():
        pytest.skip("нет handoffs_real/w5/ (снимок чистой комнаты W7)")
    assert C.min_n_support_exact(9500, 25, Fraction(1, 40), 0) == 1255
    fam = B.family_error(9500, 25, [(300, Fraction(1, 40)), (1255, Fraction(1, 40))])
    assert fam["argmax_M"] == 26 and fam["max_wrong_definite"] == pytest.approx(0.024786025794489523, rel=1e-12)
