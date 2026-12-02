"""Эталон F3 против тестовых векторов SPEC §15 и записанного выхода W9 на наборе 1329 (до прогона продукта)."""
from __future__ import annotations

import json
import random

import pytest

from . import common, screen_ref as ref


def test_spec_vectors_seed_and_draws():
    s = ref.seed_int(20261126, "bread_flour1")
    assert s == 14893552628271190718
    rng = random.Random(s)
    assert [rng.randrange(66) for _ in range(6)] == [49, 9, 7, 29, 60, 3]


def test_spec_vectors_holm():
    assert ref.holm([0.01, 0.04, 0.03], 3) == pytest.approx([0.03, 0.06, 0.06])
    out = ref.holm([0.01, None, 0.02], 3)
    assert out[0] == pytest.approx(0.03) and out[1] is None and out[2] == pytest.approx(0.04)


def test_exact_fits():
    months = [f"20{20 + i // 12:02d}-{i % 12 + 1:02d}" for i in range(60)]
    rng = random.Random(1)
    inp = [100.0]
    for _ in range(59):
        inp.append(inp[-1] * (1 + rng.choice([-1, 1]) * rng.uniform(0.01, 0.05)))
    # товар = вход (симметричный перенос 1:1 без шума): точная симметричная подгонка → p = 1
    r = ref.screen_pair({"pair_id": "x", "months": months, "output_price": list(inp), "input_price": inp})
    assert r["degenerate"] == "symmetric_exact" and r["p_value"] == 1.0


@pytest.fixture(scope="module")
def recorded():
    inp = json.loads((common.ROOT / "handoffs/w1/screen_input_1329.json").read_text(encoding="utf-8"))
    out = json.loads((common.ROOT / "handoffs/w9/signals_1329.json").read_text(encoding="utf-8"))
    return inp, out


def _close(a, b, rel=1e-7, ab=1e-9):
    return abs(a - b) <= max(ab, rel * max(abs(a), abs(b)))


def test_matches_recorded_w9_1329(recorded):
    inp, out = recorded
    mine = ref.screen(inp["pairs"])
    assert out["family"]["size"] == len(mine) == 7
    for m, s in zip(mine, out["signals"]):
        assert m["pair_id"] == s["pair_id"]
        assert m["status"] == s["status"], m["pair_id"]
        assert (m["n_months_used"], m["n_input_up"], m["n_input_down"]) == \
            (s["n_months_used"], s["n_input_up"], s["n_input_down"])
        assert m["reasons"] == s["details"]["reasons"]
        if s["status"] == "insufficient_data":
            assert m["p_value"] is None
            continue
        for k in ("cpt_up", "cpt_down", "asymmetry"):
            assert _close(m[k], s[k]), (m["pair_id"], k, m[k], s[k])
        bs = s["details"]["bootstrap"]
        assert abs(m["count_ge"] - bs["count_ge"]) <= bs["near_ties"], m["pair_id"]
        if bs["near_ties"] == 0:
            assert m["count_ge"] == bs["count_ge"]
            assert m["p_value"] == pytest.approx(s["p_value"], abs=1e-12)
            assert m["p_adjusted"] == pytest.approx(s["p_adjusted"], abs=1e-9)
        assert _close(m["t_stat"], s["details"]["t_stat"])
        assert str(ref.seed_int(20261126, m["pair_id"])) == bs["seed_int"]
