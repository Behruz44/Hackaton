"""Тесты генератора F6 (без вызова продукта)."""
from __future__ import annotations

import random

import pytest

from . import common, gen_blindspot as gb, stats


@pytest.fixture(scope="module")
def gen():
    return gb.generate("pilot:test", ["D", "B1", "B2", "V", "U"])


def test_reproducible(gen):
    again = gb.generate("pilot:test", ["V", "U"])
    assert common.sha256_obj(again["V"]) == common.sha256_obj(gen["V"])


def test_truth_on_boundaries(gen):
    assert all(not c["truth"]["claim_true"] for c in gen["B1"])
    assert all(c["truth"]["claim_true"] for c in gen["B2"])
    assert all(c["truth"]["expected"] == "insufficient_evidence" for c in gen["D"] + gen["B1"])


def test_exact_status_matches_handoff_examples():
    # handoffs/w5: второй прогон семейства из 2 — n = 1255, k = 0 -> поддержано; первый (n = 300) -> недостаточно
    assert gb.exact_status(9500, 1255, 0, 100, 0.2, 0.05, 2, True)["status_if_declared"] == "supported_within_limits"
    assert gb.exact_status(9500, 300, 0, 100, 0.2, 0.05, 2, True)["status_if_declared"] == "insufficient_evidence"
    assert gb.exact_status(9500, 1255, 12, 100, 0.2, 0.05, 2, True)["status_if_declared"] == "refuted"
    assert gb.exact_status(9500, 1255, 0, 100, 0.2, 0.05, 2, False)["status_if_declared"] == "insufficient_evidence"


def test_violations_would_be_definite_without_violation(gen):
    st = [c["truth"]["status_without_violation"] for c in gen["V"]]
    assert sum(s in gb.DEFINITE for s in st) >= 0.9 * len(st)


def test_required_n_is_minimal(gen):
    for c in gen["D"][:30]:
        cl, t = c["claim"], c["truth"]
        lvl = 0.05 / cl["family_size"]
        rn = t["required_n"]
        if rn is None:
            continue
        assert stats.support_p(cl["unflagged_records"], rn, 0, t["m_star"]) <= lvl
        assert stats.support_p(cl["unflagged_records"], rn - 1, 0, t["m_star"]) > lvl


def test_draw_k_is_hypergeometric_on_average():
    rng = random.Random(3)
    ks = [gb.draw_k(rng, 1000, 50, 200) for _ in range(3000)]
    assert abs(sum(ks) / len(ks) - 10.0) < 0.3


def test_u_cases_are_form_errors(gen):
    kinds = {c["truth"]["kind"] for c in gen["U"]}
    assert "observed_misses" in kinds and "sample_size" in kinds and "claimed_share" in kinds
