"""Тесты mc_screen на собственных синтетических данных W9 (разработка, не независимая оценка)."""
from __future__ import annotations

import copy
import json
import math
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

from mc_contracts.hashing import content_hash
from mc_screen import screen, synth
from mc_screen.baselines import b1_window_count, student_t_sf
from mc_screen.explain import LIMIT_OWN_TRIALS, LIMIT_VIEWED, MANDATORY_LIMITS
from mc_screen.model import block_indices, bootstrap_pvalue, fit, holm, pair_seed
from mc_screen.prep import InputError, prepare
from mc_screen.screen import ConfigError, dump_json
from mc_screen.tests import reference

ROOT = Path(__file__).resolve().parents[2]
DECLARED = json.loads((ROOT / "mc_screen" / "declared.json").read_text(encoding="utf-8"))
FORBIDDEN = ("сговор", "нарушение установлено", "нарушение доказано", "доказывает нарушение,", "виновн")


def cfg(**bootstrap):
    c = copy.deepcopy(DECLARED)
    c["bootstrap"].update(bootstrap)
    return c


def one(world: str, seed: int = 1, config=None, viewed=False, **changes):
    w = synth.WORLDS[world].but(world, **changes) if changes else synth.WORLDS[world]
    doc = synth.make_input([synth.generate_pair(w, seed, pair_id=world)])
    doc["source"]["viewed_before_declaration"] = viewed
    return screen(doc, config or cfg(replicates=199))["signals"][0]


def manual_pair(out_prices, in_prices, pid="p"):
    months = [f"{2020 + i // 12}-{i % 12 + 1:02d}" for i in range(len(out_prices))]
    return {"pair_id": pid, "output_name": "товар", "input_name": "вход", "months": months,
            "output_price": out_prices, "input_price": in_prices}


# ---------- сверка с медленной записью «в лоб» ----------

@pytest.mark.parametrize("world,seed", [("null_base", 3), ("alt_magnitude", 3), ("null_missing", 3),
                                        ("null_noise_ar_pos", 5), ("alt_lag3_only", 2)])
def test_matches_reference(world, seed):
    c = cfg(replicates=199)
    pair = synth.generate_pair(synth.WORLDS[world], seed, pair_id=world)
    s = screen(synth.make_input([pair]), c)["signals"][0]
    r = reference.pvalue(pair["output_price"], pair["input_price"], c["lag_k"], 199, c["bootstrap"]["block_length"],
                         pair_seed(c["bootstrap"]["seed"], world))
    assert s["n_months_used"] == r["n"]
    assert s["details"]["bootstrap"]["count_ge"] == r["count_ge"]
    assert s["p_value"] == pytest.approx(r["p_value"], abs=1e-12)
    assert s["asymmetry"] == pytest.approx(r["asymmetry"], abs=1e-8)
    assert s["details"]["t_stat"] == pytest.approx(r["t_stat"], rel=1e-8)


def test_random_number_order_vectors():
    """Тестовые векторы SPEC 7.3: зерно пары и первые индексы блоков."""
    seed_int = pair_seed(20261126, "bread_flour1")
    assert seed_int == 14893552628271190718
    rng = random.Random(seed_int)
    assert [rng.randrange(66) for _ in range(6)] == [49, 9, 7, 29, 60, 3]
    idx = block_indices(random.Random(seed_int), 10, 4)
    assert len(idx) == 10
    rng = random.Random(seed_int)
    starts = [rng.randrange(10) for _ in range(3)]
    assert idx == [(s + i) % 10 for s in starts for i in range(4)][:10]


# ---------- подготовка рядов и вход ----------

def test_gap_breaks_differences():
    p = manual_pair([1, 2, None, 4, 5, 6], [1, 1, 1, 1, 1, 1])
    s = prepare(p, 0)
    assert s.dp[2] is None and s.dp[3] is None and s.dp[4] is not None
    assert s.rows == [1, 4, 5]
    s1 = prepare(manual_pair([1] * 6, [1, 2, None, 4, 5, 6]), 1)
    assert s1.rows == [5]            # нужны dc[t] и dc[t-1]: месяцы 3 и 4 разорваны пропуском


@pytest.mark.parametrize("mutate,needle", [
    (lambda d: d["pairs"][0]["months"].__setitem__(1, "2020-03"), "подряд"),
    (lambda d: d["pairs"][0]["output_price"].pop(), "длины"),
    (lambda d: d["pairs"][0]["input_price"].__setitem__(0, 0.0), "input_price"),
    (lambda d: d["pairs"][0]["input_price"].__setitem__(0, float("nan")), "NaN"),
    (lambda d: d["pairs"].append(copy.deepcopy(d["pairs"][0])), "повтор"),
    (lambda d: d.__setitem__("schema", "mc_screen.input/0.2"), "schema"),
])
def test_input_rejected(mutate, needle):
    doc = synth.make_input([synth.generate_pair(synth.BASE, 1, pair_id="a")])
    mutate(doc)
    with pytest.raises(InputError, match=needle):
        screen(doc, cfg())


def test_config_rejected():
    c = cfg()
    c["min_data"]["rows"] = 2 * c["lag_k"] + 3
    with pytest.raises(ConfigError):
        screen(synth.make_input([synth.generate_pair(synth.BASE, 1)]), c)
    c = cfg(block_length=1000)
    with pytest.raises(ConfigError):
        screen(synth.make_input([synth.generate_pair(synth.BASE, 1)]), c)
    c = cfg()
    c["extra"] = 1
    with pytest.raises(ConfigError):
        screen(synth.make_input([synth.generate_pair(synth.BASE, 1)]), c)


# ---------- минимум данных ----------

def test_short_series_insufficient():
    s = one("alt_short_series")
    assert s["status"] == "insufficient_data" and "too_few_rows" in s["details"]["reasons"]
    assert all(s[k] is None for k in ("cpt_up", "cpt_down", "asymmetry", "p_value", "p_adjusted"))
    assert "не означает ни наличия, ни отсутствия" in s["explanation"]["text"]
    assert s["needed_data"][0].startswith("Более длинный ряд")


def test_inflation_few_declines_insufficient():
    """Сильная инфляция цены входа: месяцев снижения мало — insufficient_data, а не no_signal."""
    s = one("null_base", input_drift=0.05, input_sd=0.02)
    assert s["n_input_down"] < DECLARED["min_data"]["input_down"]
    assert s["status"] == "insufficient_data" and "too_few_input_down" in s["details"]["reasons"]
    assert s["details"]["baselines"]["b2"]["status"] == "insufficient_data"


def test_monotone_input_never_tested():
    n = 70
    p = manual_pair([100 * 1.01 ** i for i in range(n)], [50 * 1.02 ** i for i in range(n)])
    out = screen(synth.make_input([p]), cfg())
    s = out["signals"][0]
    assert s["status"] == "insufficient_data" and s["n_input_down"] == 0


def test_heavy_missing_insufficient():
    s = one("null_base", missing_share=0.25)
    assert s["status"] == "insufficient_data"


def test_collinear_design_insufficient():
    """Вход меняется с периодом 2: столбцы лагов линейно зависимы — тест не выполняется."""
    n = 70
    lc = [math.log(50) + (0.03 if i % 2 else -0.03) for i in range(n)]
    out = [100 * (1 + 0.001 * ((i * 7) % 5)) for i in range(n)]
    p = manual_pair(out, [math.exp(v) for v in lc])
    s = screen(synth.make_input([p]), cfg())["signals"][0]
    assert s["status"] == "insufficient_data" and s["details"]["reasons"] == ["collinear_design"]


# ---------- вырожденные случаи ----------

def test_exact_symmetric_fit_gives_p_one():
    pair = synth.generate_pair(synth.BASE.but("x", noise_sd=0.0, output_drift=0.0, input_ar=0.0,
                                              b_up=(0.5,), b_down=(0.5,)), 1, pair_id="x")
    s = screen(synth.make_input([pair]), cfg())["signals"][0]
    assert s["status"] == "no_signal" and s["p_value"] == 1.0
    assert s["details"]["degenerate"] == "symmetric_exact"


def test_exact_asymmetric_fit_is_signal():
    pair = synth.generate_pair(synth.BASE.but("x", noise_sd=0.0, output_drift=0.0, b_up=(0.6, 0.1),
                                              b_down=(0.2, 0.0)), 1, pair_id="x")
    s = screen(synth.make_input([pair]), cfg())["signals"][0]
    assert s["details"]["degenerate"] == "exact_fit"
    assert s["status"] == "signal" and s["p_value"] == pytest.approx(1 / 1000)
    assert s["asymmetry"] == pytest.approx(0.5, abs=1e-6)


# ---------- поведение на мирах ----------

def test_strong_asymmetry_detected_with_explanation():
    s = one("alt_magnitude_quiet", config=cfg())
    assert s["status"] == "signal"
    assert 0.15 < s["asymmetry"] < 0.75          # истинное A = 0,43; оценка шумная
    assert len(s["explanation"]["by_lag"]) == DECLARED["lag_k"] + 1
    assert s["explanation"]["by_lag"][-1]["cumulative_asymmetry"] == pytest.approx(s["asymmetry"], abs=1e-8)
    assert s["details"]["episodes_found"] >= len(s["explanation"]["episodes"]) >= 1
    assert all(e["shortfall"] > DECLARED["explanation"]["episode_min_gap"] for e in s["explanation"]["episodes"])
    text = s["explanation"]["text"]
    assert text.startswith("Сигнал для исследования, не доказательство нарушения.")
    assert "учтены все изменения цены входа в окне" in text and "только на это снижение" in text
    cpt_sym = s["details"]["symmetric_model"]["cpt"]
    for e in s["explanation"]["episodes"]:
        assert e["shortfall"] == pytest.approx(e["output_change_actual"] - e["output_change_symmetric_window"], abs=1e-9)
        assert e["response_to_this_decline_symmetric"] == pytest.approx(cpt_sym * e["input_change"], abs=1e-9)


def test_symmetric_world_no_signal_typically():
    """Мелкая проверка размера (20 миров); основное измерение — evaluate на 500 мирах."""
    hits = sum(one("null_base", seed=i)["status"] == "signal" for i in range(20))
    assert hits <= 4


def test_holm():
    assert holm([0.01, 0.04, 0.03], 3) == [0.03, 0.06, 0.06]
    assert holm([0.01, None, 0.02], 3) == [0.03, None, 0.04]
    assert holm([0.5, 0.6], 2) == [1.0, 1.0]
    with pytest.raises(ValueError):
        holm([0.1, 0.2], 1)


def test_family_uses_all_pairs():
    pairs = [synth.generate_pair(synth.WORLDS[w], 1, pair_id=w)
             for w in ("alt_magnitude_quiet", "null_base", "alt_short_series")]
    out = screen(synth.make_input(pairs), cfg())
    assert out["family"] == {"alpha": 0.05, "method": "holm", "size": 3}
    sig = out["signals"]
    assert sig[2]["status"] == "insufficient_data"
    expected = holm([s["p_value"] for s in sig], 3)
    assert expected[2] is None and sig[2]["p_adjusted"] is None
    for s, e in zip(sig[:2], expected[:2]):
        assert s["p_adjusted"] == pytest.approx(e, abs=1e-9)
    # размер семейства 3, хотя p-значений два: поправка не мягче, чем при двух парах
    assert max(s["p_adjusted"] for s in sig[:2]) >= min(1.0, 2 * min(s["p_value"] for s in sig[:2])) - 1e-9


# ---------- baseline ----------

def test_student_t_sf_values():
    assert student_t_sf(0.0, 7) == pytest.approx(0.5)
    assert student_t_sf(1.0, 1) == pytest.approx(0.25, abs=1e-12)
    assert student_t_sf(-1.0, 1) == pytest.approx(0.75, abs=1e-12)
    assert student_t_sf(2.228138851986, 10) == pytest.approx(0.025, abs=1e-9)
    assert student_t_sf(1.812461123, 10) == pytest.approx(0.05, abs=1e-8)
    assert student_t_sf(math.inf, 5) == 0.0


def test_b1_hand_example():
    # 14 месяцев; окна 12: t = 12, 13
    lc = [1.0] * 14
    lc[12], lc[13] = 0.9, 1.0
    lp = [2.0] * 14
    p = manual_pair([math.exp(v) for v in lp], [math.exp(v) for v in lc])
    s = prepare(p, 0)
    r = b1_window_count(s, {"window_months": 12, "dead_zone": 0.01, "min_down_windows": 1, "share_threshold": 0.5})
    assert r == {"status": "signal", "n_windows": 2, "n_input_down_windows": 1, "n_output_not_down": 1, "share": 1.0}
    r = b1_window_count(s, {"window_months": 12, "dead_zone": 0.01, "min_down_windows": 2, "share_threshold": 0.5})
    assert r["status"] == "insufficient_data" and r["share"] is None


def test_b2_is_student_of_same_t():
    s = one("null_base", seed=4)
    assert s["details"]["baselines"]["b2"]["p_value"] == pytest.approx(
        student_t_sf(s["details"]["t_stat"], s["details"]["degrees_of_freedom"]), abs=1e-9)


# ---------- выход ----------

def test_output_contract_and_wording():
    pairs = [synth.generate_pair(synth.WORLDS[w], 2, pair_id=w)
             for w in ("alt_magnitude_quiet", "null_base", "alt_short_series")]
    doc = synth.make_input(pairs)
    doc["source"]["viewed_before_declaration"] = True
    out = screen(doc, cfg())
    assert out["content_hash"] == content_hash(out)
    assert out["not_a_legal_finding"] is True and out["source"]["viewed_before_declaration"] is True
    statuses = {s["status"] for s in out["signals"]}
    assert statuses == {"signal", "no_signal", "insufficient_data"}
    for s in out["signals"]:
        assert set(MANDATORY_LIMITS) <= set(s["limits"]) and LIMIT_VIEWED in s["limits"]
        assert (LIMIT_OWN_TRIALS in s["limits"]) == (s["status"] == "signal")
        assert (LIMIT_OWN_TRIALS in s["explanation"]["text"]) == (s["status"] == "signal")
        assert "применение метода, а не его проверка" in s["explanation"]["text"]
        low = s["explanation"]["text"].lower()
        assert not any(f in low for f in FORBIDDEN)
        assert s["needed_data"]


def test_cli_deterministic_bytes(tmp_path):
    pairs = [synth.generate_pair(synth.WORLDS[w], 7, pair_id=w) for w in ("alt_magnitude", "null_trend")]
    src = tmp_path / "in.json"
    src.write_text(json.dumps(synth.make_input(pairs), ensure_ascii=False), encoding="utf-8")
    outs = []
    for name in ("a.json", "b.json"):
        r = subprocess.run([sys.executable, "-m", "mc_screen.run", "--input", str(src), "--config",
                            str(ROOT / "mc_screen" / "declared.json"), "-o", str(tmp_path / name)],
                           cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert "не доказательство нарушения" in r.stdout
        outs.append((tmp_path / name).read_bytes())
    assert outs[0] == outs[1]
    doc = json.loads(outs[0])
    assert dump_json(doc).encode("utf-8") == outs[0]


def test_cli_rejects_bad_input(tmp_path):
    src = tmp_path / "in.json"
    src.write_text('{"schema": "x"}', encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "mc_screen.run", "--input", str(src), "--config",
                        str(ROOT / "mc_screen" / "declared.json"), "-o", str(tmp_path / "o.json")],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 2 and not (tmp_path / "o.json").exists()


def test_speed_seven_pairs_seventy_months():
    pairs = [synth.generate_pair(synth.BASE.but(f"t{i}", months=70), i, pair_id=f"t{i}") for i in range(7)]
    started = time.perf_counter()
    screen(synth.make_input(pairs), DECLARED)
    assert time.perf_counter() - started < 30.0


def test_bootstrap_rejects_long_block():
    s = prepare(synth.generate_pair(synth.BASE, 1), 3)
    f = fit(s)
    with pytest.raises(ValueError):
        bootstrap_pvalue(f, 99, f.n + 1, 1)
