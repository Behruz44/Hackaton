"""Тесты независимого пересчёта скрининга (SPEC pts_adl_asymmetry 0.1.1, раздел 15 и синтетика)."""
import json
import math
import random

import pytest

from mc_verify import screening_recalc as sr
from .conftest import ROOT
from mc_verify.screening_recalc import source_path

CFG = json.loads(source_path("declared.json").read_text(encoding="utf-8"))


# ---------- тестовые векторы раздела 15

def test_seed_vector():
    s = sr.seed_int_for(20261126, "bread_flour1")
    assert s == 14893552628271190718
    rng = random.Random(s)
    assert [rng.randrange(66) for _ in range(6)] == [49, 9, 7, 29, 60, 3]


def test_holm_vectors():
    assert sr.holm([0.01, 0.04, 0.03], 3) == pytest.approx([0.03, 0.06, 0.06])
    got = sr.holm([0.01, None, 0.02], 3)
    assert got[1] is None and got[0] == pytest.approx(0.03) and got[2] == pytest.approx(0.04)


@pytest.mark.parametrize("t,nu,p", [(2.228138851986, 10, 0.025), (1.812461123, 10, 0.05), (1.0, 1, 0.25)])
def test_student_vectors(t, nu, p):
    assert sr.student_sf(t, nu) == pytest.approx(p, abs=1e-9)
    assert sr.student_sf(-t, nu) == pytest.approx(1 - p, abs=1e-9)


def test_student_special():
    assert sr.student_sf(math.inf, 5) == 0.0 and sr.student_sf(-math.inf, 5) == 1.0 and sr.student_sf(0.0, 5) == 0.5


def test_block_series_order():
    rng = random.Random(sr.seed_int_for(20261126, "bread_flour1"))
    e = list(range(66))
    u = sr.bootstrap_series(rng, e, 4)
    # первые блоки начинаются с 49, 9, 7 (вектор раздела 15), блок круговой
    assert u[:12] == [49, 50, 51, 52, 9, 10, 11, 12, 7, 8, 9, 10] and len(u) == 66


# ---------- синтетика с известным ответом

def _months(n, y0=2020):
    return [f"{y0 + i // 12}-{i % 12 + 1:02d}" for i in range(n)]


def _pair(dp_fn, n=80, seed=1, pid="syn"):
    rng = random.Random(seed)
    dc = [0.0] + [rng.choice([-1, 1]) * rng.uniform(0.01, 0.05) for _ in range(n - 1)]
    lc = [0.0]
    for x in dc[1:]:
        lc.append(lc[-1] + x)
    lp = [0.0]
    for t in range(1, n):
        lp.append(lp[-1] + dp_fn(dc, t, rng))
    return {"pair_id": pid, "output_name": "o", "input_name": "i", "months": _months(n),
            "output_price": [math.exp(x) for x in lp], "input_price": [math.exp(x) for x in lc]}


def _doc(*pairs):
    return {"schema": "mc_screen.input/0.1", "synthetic": True,
            "source": {"name": "w7", "ref": "w7", "sha256": None, "viewed_before_declaration": False},
            "pairs": list(pairs)}


def _lag(dc, t, k):
    return dc[t - k] if t - k >= 1 else 0.0


def test_exact_asymmetric_fit_known_answer():
    # dp = 0.001 + 0.6·max(dc_t,0) + 0.2·max(dc_{t-1},0) + 0.3·min(dc_t,0): CPT⁺ = 0.8, CPT⁻ = 0.3, A = 0.5
    f = lambda dc, t, rng: 0.001 + 0.6 * max(_lag(dc, t, 0), 0) + 0.2 * max(_lag(dc, t, 1), 0) + 0.3 * min(_lag(dc, t, 0), 0)
    out = sr.screen(_doc(_pair(f)), CFG)[0]
    assert out["details"]["degenerate"] == "exact_fit"
    assert out["cpt_up"] == pytest.approx(0.8, abs=1e-8)
    assert out["cpt_down"] == pytest.approx(0.3, abs=1e-8)
    assert out["asymmetry"] == pytest.approx(0.5, abs=1e-8)
    assert out["p_value"] == pytest.approx(0.001)  # раздел 15: точная асимметричная подгонка, A > 0, R = 999
    assert out["status"] == "signal" and out["details"]["bootstrap"]["count_ge"] == 0
    assert out["details"]["bootstrap"]["seed_int"] is None and out["details"]["t_stat"] is None


def test_exact_symmetric_fit_p_one():
    f = lambda dc, t, rng: 0.002 + 0.7 * _lag(dc, t, 0) + 0.1 * _lag(dc, t, 2)
    out = sr.screen(_doc(_pair(f)), CFG)[0]
    assert out["details"]["degenerate"] == "symmetric_exact"
    assert out["p_value"] == 1.0 and out["status"] == "no_signal"
    assert out["details"]["symmetric_model"]["cpt"] == pytest.approx(0.8, abs=1e-8)


def test_noisy_symmetric_and_asymmetric():
    sym = lambda dc, t, rng: 0.5 * _lag(dc, t, 0) + 0.3 * _lag(dc, t, 1) + rng.gauss(0, 0.004)
    asym = lambda dc, t, rng: 0.9 * max(_lag(dc, t, 0), 0) + 0.1 * min(_lag(dc, t, 0), 0) + rng.gauss(0, 0.001)
    out = sr.screen(_doc(_pair(sym, n=120, seed=3, pid="s"), _pair(asym, n=120, seed=4, pid="a")), CFG)
    s, a = out
    assert s["details"]["degenerate"] is None and a["details"]["degenerate"] is None
    # истинное A = 0.8; ошибка суммы 8 коэффициентов при σ = 0.001 и n = 116 — порядка 0.02
    assert a["asymmetry"] == pytest.approx(0.8, abs=0.1) and a["status"] == "signal"
    assert a["p_value"] == pytest.approx(0.001)
    assert s["p_value"] > 0.01
    # ускоренный путь и полная переоценка каждого повтора дают тот же count_ge
    full = sr.screen(_doc(_pair(sym, n=120, seed=3, pid="s")), CFG, full_refit_check=True)[0]
    assert full["_aux"]["count_ge_full_refit"] == full["details"]["bootstrap"]["count_ge"]


# ---------- отказ при малом числе данных и отклонение входа

def test_insufficient_data_short_series():
    f = lambda dc, t, rng: 0.5 * _lag(dc, t, 0) + rng.gauss(0, 0.01)
    good = _pair(f, n=80, seed=5, pid="good")
    short = _pair(f, n=30, seed=6, pid="short")
    out = sr.screen(_doc(good, short), CFG)
    sh = out[1]
    assert sh["status"] == "insufficient_data"
    assert "too_few_rows" in sh["details"]["reasons"]
    assert sh["n_months_used"] == 30 - 4
    for k in ("cpt_up", "cpt_down", "asymmetry", "p_value", "p_adjusted"):
        assert sh[k] is None
    assert sh["explanation"]["by_lag"] == [] and sh["details"]["baselines"]["b2"]["status"] == "insufficient_data"
    assert sh["needed_data"][0].startswith("Более длинный ряд без пропусков: не менее 36")
    # пара без p всё равно в размере семейства: p_adjusted хорошей пары = min(1, 2·p)
    assert out[0]["p_adjusted"] == pytest.approx(min(1.0, 2 * out[0]["p_value"]))


def test_insufficient_data_few_declines():
    f = lambda dc, t, rng: 0.5 * _lag(dc, t, 0) + rng.gauss(0, 0.01)
    p = _pair(f, n=80, seed=7)
    ip = [1.0]
    for i in range(1, 80):
        ip.append(ip[-1] * (1.02 if i % 10 else 0.98))  # 7 снижений
    p["input_price"] = ip
    out = sr.screen(_doc(p), CFG)[0]
    assert out["details"]["reasons"] == ["too_few_input_down"] and out["status"] == "insufficient_data"


def test_gap_breaks_series():
    f = lambda dc, t, rng: 0.5 * _lag(dc, t, 0) + rng.gauss(0, 0.01)
    p = _pair(f, n=80, seed=8)
    p["input_price"][40] = None
    out = sr.screen(_doc(p), CFG)[0]
    # пропуск цены входа исключает K + 2 = 5 строк (раздел 5)
    assert out["n_months_used"] == 80 - 4 - 5


@pytest.mark.parametrize("mut", ["nan", "dup", "len", "gap", "neg"])
def test_rejected_inputs(mut):
    f = lambda dc, t, rng: 0.5 * _lag(dc, t, 0)
    a, b = _pair(f, n=50, pid="a"), _pair(f, n=50, pid="b")
    if mut == "nan":
        a["input_price"][3] = float("nan")
    elif mut == "dup":
        b["pair_id"] = "a"
    elif mut == "len":
        a["months"] = a["months"][:-1]
    elif mut == "gap":
        a["months"][10] = "2030-01"
    elif mut == "neg":
        a["output_price"][2] = 0.0
    with pytest.raises(sr.Rejected):
        sr.screen(_doc(a, b), CFG)


# ---------- реальные пары: совпадение с выходом автора и хеши

@pytest.fixture(scope="module")
def report():
    return sr.main()


def test_real_pairs_match_author(report):
    s = report["summary"]
    assert s["pairs"] == 7
    assert s["mismatches"] == [], s["mismatches"][:5]


def test_real_hashes(report):
    h = report["hash_checks"]
    assert h["content_hash_consistent"] and h["config_sha256_match"] and h["input_sha256_match"]


def test_real_count_ge_two_ways(report):
    for p in report["pairs"]:
        c = p.get("p_value_checks")
        if c:
            assert c["count_ge_author"] == c["count_ge_w7_accelerated"] == c["count_ge_w7_full_refit_each_replicate"]
